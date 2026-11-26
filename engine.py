"""Fishing loop and optional normal-UI leveler."""
import json
import re
import threading
import time
from collections import Counter, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from math import dist

import cv2
import numpy as np

from capture import Inputs, find_game, game_frame
from vision import CATALOG, FishingVision, OCR, find_fishing_card_button, find_text, identify_fish, normalized


def decide_catch(species, protected, food, leveler):
    if species is None:
        return 'unknown'
    return 'keep' if species in protected or (leveler and species in food) else 'sell'


GAME_NAMES = {'cast':'Cast', 'speed':'Speed Bar', 'ring':'Circle Selector',
              'tile':'Tile Beats', 'letter':'Quick Letter Type'}


class MinigameTiming:
    """Schedule normal key presses from fresh, visible target positions."""
    def __init__(self):
        self.phase = ''
        self.entered = 0.
        self.pressed = {}
        self.positions = {}
        self.last_letter = None
        self.phase_presses = 0
        self.samples = deque(maxlen=8)
        self.deadline = None
        # The timing trace includes the delay between a visible sample and
        # the game frame that accepts the key press.
        self.input_lead = .021

    def motion(self, at, *values):
        """Fit recent motion, ignoring repeated compositor frames and turns."""
        if self.samples:
            stamp, previous = self.samples[-1]
            if at-stamp>.110:
                self.samples.clear()
            elif max(abs(a-b) for a,b in zip(values,previous))<1.25:
                return None
            elif len(self.samples)>1:
                _,before = self.samples[-2]
                if any((a-b)*(b-c)<-4 for a,b,c in zip(values,previous,before)):
                    self.samples.clear()
        self.samples.append((at,values))
        while len(self.samples)>1 and at-self.samples[0][0]>.082:
            self.samples.popleft()
        stamp,previous = self.samples[0]
        if at-stamp<.009:
            return None
        return tuple((a-b)/(at-stamp) for a,b in zip(values,previous))

    def predict(self, kind, at, now, offset, speed, tolerance):
        if abs(speed)<10:
            if abs(offset)<tolerance:
                self.deadline = (kind,now,now+.010)
            return
        crossing = at-offset/speed-self.input_lead
        margin = min(.014,tolerance/abs(speed))
        if now-margin<=crossing<=now+.048:
            self.deadline = (kind,max(now,crossing),crossing+margin)

    def due(self, now):
        if self.deadline is None:
            return None
        kind,fire,expires = self.deadline
        if now>expires or self.phase!=kind:
            self.deadline = None
            return None
        if now>=fire:
            self.deadline = None
            self.pressed[kind] = now
            self.phase_presses += 1
            self.samples.clear()
            return kind
        return None

    def wait_due(self, stop, clock=time.monotonic):
        if self.deadline is None:
            return None
        _,fire,_ = self.deadline
        if stop.wait(max(0.,fire-clock())):
            return None
        return self.due(clock())

    def velocity(self, key, position, at, fallback, minimum, maximum):
        previous = self.positions.get(key)
        self.positions[key] = (position,at)
        if previous and .005 <= at-previous[1] <= .12:
            speed = (position-previous[0])/(at-previous[1])
            if minimum <= speed <= maximum:
                return speed
        return fallback

    def keys(self, observation, at, now):
        kind = observation['kind']
        if kind=='unknown':
            return []
        if self.phase!=kind:
            self.phase,self.entered = kind,at
            self.positions.clear()
            self.samples.clear()
            self.deadline = None
            self.last_letter = None
            self.phase_presses = 0
        if now-at>.075:
            return []
        lead = now-at+self.input_lead
        elapsed = now-self.pressed.get(kind,float('-inf'))
        keys = []
        if kind in ('ready','hook') and elapsed>.8:
            keys = ['space']
        elif kind=='tile':
            for lane,y,_score in observation['notes']:
                speed = self.velocity(lane,y,at,365,100,700)
                if now-self.pressed.get(('tile',lane),float('-inf'))<.19:
                    continue
                projected = y+speed*lead
                # The game's Great zone is centered at y=649, ±24 px.
                if 637<=projected<=667 and y>=600:
                    keys.append(lane)
                    self.pressed['tile',lane] = now
        elif kind in ('cast','speed'):
            left,right = observation['target']
            selector = observation['selector']
            center = (left+right)/2
            offset = selector-center
            motion = self.motion(at,selector,center)
            if (self.phase_presses < (1 if kind=='cast' else 8)
                    and elapsed>.30 and at-self.entered>.32):
                if motion is None and (observation['hit'] and right-left>=75):
                    self.deadline = (kind,now,now+.010)
                elif motion is not None and (right-left>=75 or at-self.samples[0][0]>=.034):
                    self.deadline = None
                    selector_speed,target_speed = motion
                    relative = selector_speed-target_speed
                    crossing = -offset/relative if abs(relative)>10 else 0.
                    bar_half = 294.5 if kind=='cast' else 333.
                    strip_half = observation.get('strip_width',right-left)/2
                    on_bar = abs(selector+selector_speed*crossing-640)<bar_half
                    on_target = abs(center+target_speed*crossing-640)<bar_half-strip_half+3
                    slow_enough = (right-left>=36 or selector_speed*target_speed>=0
                                   or at-self.entered>10)
                    if on_bar and on_target and slow_enough and abs(relative)<3400:
                        self.predict(kind,at,now,offset,relative,max(3.,(right-left)*.37))
        elif kind=='ring':
            diameter = observation['diameter']
            motion = self.motion(at,diameter)
            if elapsed>.35:
                if (motion and -1350<motion[0]<-80 and len(self.samples)>=3
                        and at-self.samples[0][0]>=.039):
                    self.deadline = None
                    self.predict(kind,at,now,diameter-216,motion[0],19.)
                elif (self.deadline is None and 210<=diameter<=229
                      and now-at<.024):
                    self.deadline = (kind,now,now+.014)
        elif kind=='letter':
            position = observation['position']
            if elapsed>.17 and (not self.last_letter or dist(position,self.last_letter)>9 or elapsed>.55):
                keys = [observation['key']]
                self.last_letter = position
        if kind in ('cast','speed','ring') and self.due(now):
            return ['space']
        if keys:
            self.pressed[kind] = now
            self.phase_presses += len(keys)
        return keys


@dataclass
class GradeWindow:
    at: float
    game: str
    count: int
    lanes: tuple = ()
    baseline: object = None
    great_lanes: set = field(default_factory=set)
    popup: str = ''


class CatchGrades:
    def __init__(self):
        self.pending = deque()
        self.counts = defaultdict(Counter)
        self.unprompted_bad = 0.

    def expect(self, kind, count, now, lanes=(), baseline=None):
        if kind in GAME_NAMES:
            self.pending.append(GradeWindow(now,kind,count,lanes,baseline))

    def finish_window(self):
        window = self.pending.popleft()
        counts = self.counts[window.game]
        great = len(window.great_lanes)
        if window.popup=='Great':
            great = max(great,1)
        lower = window.popup in ('Bad','Alright')
        if lower:
            counts[window.popup] += 1
            great = min(great,window.count-1)
        counts['Great'] += great
        counts['unverified'] += window.count-great-int(lower)

    def observe(self, grades, kind, at, frame=None, vision=None):
        while self.pending and at-self.pending[0].at>.37:
            self.finish_window()
        if self.pending:
            window = self.pending[0]
            age = at-window.at
            if window.baseline is not None and frame is not None and .035<=age<=.19:
                window.great_lanes.update(vision.tile_greats(window.baseline,frame,window.lanes))
            if age>=.075 and not window.popup:
                # Prefer a lower grade if two sprites were drawn together.
                window.popup = next((grade for grade in ('Bad','Alright','Great')
                                     if grades.get(grade,(0,0))[1]>=108),'')
                if window.popup=='Bad':
                    self.unprompted_bad = at
            if (window.baseline is None and window.popup or age>=.23
                    or window.popup=='Great' and len(window.great_lanes)==window.count):
                self.finish_window()
                return
        if (kind in GAME_NAMES and not self.pending and grades.get('Bad',(0,0))[1]>=108
                and at-self.unprompted_bad>.26):
            self.counts[kind]['Bad'] += 1
            self.unprompted_bad = at

    def report(self, log):
        while self.pending:
            self.finish_window()
        for kind, counts in self.counts.items():
            log(f'{GAME_NAMES[kind]} · {counts["Great"]} Great, {counts["Alright"]} Alright, '
                f'{counts["Bad"]} Bad, {counts["unverified"]} unverified')
        minimum = {'cast':1,'speed':8,'ring':5,'tile':6,'letter':4}
        return {kind for kind,c in self.counts.items() if c['Great']>=minimum[kind] and not (
            c['Alright'] or c['Bad'] or c['unverified'])}


class Worker:
    def __init__(self, capture, settings, log=print, preview=lambda _:None, finished=lambda:None):
        self.capture, self.settings, self.log, self.preview, self.finished = capture, settings, log, preview, finished
        self.stop = threading.Event()
        self.ocr = OCR()
        self.vision = FishingVision()
        self.count = self.kept = self.sold = self.fed = 0
        self.inputs = None
        self.last_action = 0.
        self.last_state = ''
        self.state_since = self.last_recognized = time.monotonic()
        self.last_result_at = 0.

    def frame(self):
        self.inputs.check()
        return self.capture.frame(self.settings['crop'])[0]

    def wait(self, seconds):
        deadline = time.monotonic()+seconds
        while time.monotonic()<deadline:
            self.inputs.check()
            if self.stop.wait(.025):
                raise InterruptedError('Stopped.')

    def words(self):
        return self.ocr.read(self.frame())

    def click_line(self, line, delay=.6):
        if line is None:
            raise RuntimeError('A required game control was not recognized. No click sent.')
        self.inputs.click(*line.center)
        self.wait(delay)

    def state(self, name):
        if name != self.last_state:
            self.log(name)
            self.last_state, self.state_since = name,time.monotonic()

    def navigate(self, goal):
        location = self.settings['location']
        route = next((r for r in CATALOG['locations'] if r['name']==location),None)
        action_counts = {}
        waiting_for_cast = False

        def move(label, position, delay=.65):
            action_counts[label] = action_counts.get(label, 0) + 1
            if action_counts[label] > 2:
                raise RuntimeError(f'The game did not advance after {label}. Open the fishing spot manually and retry.')
            self.state(f'Navigating: {label}')
            self.inputs.click(*position)
            self.wait(delay)

        for _ in range(22):
            frame = self.frame()
            self.preview(frame)
            lines = self.ocr.read(frame)
            if not lines:
                self.wait(.5)
                continue
            if goal=='team' and find_text(lines,'Collection') and find_text(lines,'owned'):
                return
            if goal=='fish':
                observation = self.vision.fast(frame)
                if observation['kind'] in {'ready','cast','hook','ring','tile','letter','speed'}:
                    return
                top_lines = [line for line in lines if line.y < 56]
                if find_text(top_lines, 'Difficulty') and any(
                    find_text(top_lines, place['name']) for place in CATALOG['locations']
                ):
                    self.state('At the fishing spot, waiting for Cast')
                    waiting_for_cast = True
                if not route:
                    raise RuntimeError('Choose a fishing location for returning after leveling.')
                map_header = lines
                if find_text([line for line in lines if line.y < 65], 'Select a'):
                    header_image = cv2.resize(frame[:84], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
                    map_header = self.ocr.read(header_image) + lines
                go = find_text(lines,'Go fishing here')
                if not go and find_text(map_header, 'Select a fishing point'):
                    go = find_fishing_card_button(frame, lines, location, self.ocr)
                if go:
                    if not find_text(lines,location):
                        raise RuntimeError('Selected location does not match the return location.')
                    move(f'entering {location}', go.center, 1.2)
                    waiting_for_cast = True
                    continue
                if waiting_for_cast:
                    self.wait(.3)
                    continue
                if find_text(lines,'Reach Level'):
                    raise RuntimeError('This fishing location is still locked in-game.')
                if find_text(map_header,'Select a continent'):
                    move('selecting the continent', route['clicks'][0]);continue
                if find_text(map_header,'Select a region'):
                    if not find_text(map_header,route['continent']):
                        back = find_text(lines,'Back')
                        if not back:
                            raise RuntimeError('The region map is open, but Back was not recognized.')
                        move('backing out of the region map', back.center);continue
                    move('selecting the region', route['clicks'][1]);continue
                if find_text(map_header,'Select a fishing point'):
                    expected = route['region'] or route['continent']
                    if not find_text(map_header,expected):
                        back = find_text(lines,'Back')
                        if not back:
                            raise RuntimeError('The fishing map is open, but Back was not recognized.')
                        move('backing out of the fishing map', back.center);continue
                    if find_text(lines,'fish species here') and find_text(lines,location):
                        raise RuntimeError(f'The {location} card is open, but its Go fishing here button is unreadable.')
                    move(f'selecting {location}', route['clicks'][-1]);continue
                go = find_text(lines,'GO FISHING',exact=True)
                if go:
                    move('opening the fishing map', go.center);continue
                fish = find_text(lines,'FISHING',exact=True)
                if fish:
                    move('opening Fishing', fish.center);continue
            if goal=='team':
                button = find_text(lines,'TEAM BUILDER',exact=True) or find_text(lines,'BATTLE',exact=True)
                if button:
                    self.click_line(button);continue
            button = (find_text(lines,'Main Menu',exact=True) or find_text(lines,'Return',exact=True)
                      or find_text(lines,'Menu',exact=True))
            if not button and (goal == 'team' or find_text(lines, 'Collection')):
                button = find_text(lines,'Back',exact=True)
            if button:
                move(f'pressing {button.text}', button.center);continue
            raise RuntimeError('Navigation stopped on an unfamiliar screen. Open the fishing screen or Team Builder and restart.')
        if waiting_for_cast:
            raise RuntimeError('Could not recognize Cast at the fishing spot. Check the game-area preview.')
        raise RuntimeError('Navigation took too many steps; stopped without guessing.')

    def level_popup(self, skin):
        lines=self.words()
        level_line=find_text(lines,'Level')
        if not find_text(lines,'This Linguine'):
            raise RuntimeError('The normal Level Up popup was not recognized.')
        # Header identity must match before any food is consumed.
        if not any(normalized(l.text)==normalized(skin) for l in lines):
            raise RuntimeError('Could not verify the selected Linguine. Feeding stopped.')
        foods=sorted([f for f in CATALOG['fish'] if f['id'] in self.settings['food']
                      and f['id'] not in self.settings['protected'] and f['np']>0], key=lambda f:-f['np'])
        attempts=0
        while attempts<250:
            lines=self.words()
            if find_text(lines,'Level MAX') or find_text(lines,'fully leveled'):
                self.log(skin+' reached level 20.');return True
            match=re.search(r'Level\s+(\d+)', ' '.join(l.text for l in lines),re.I)
            if not match:
                raise RuntimeError('Cannot read the level; feeding stopped.')
            lv=int(match.group(1))
            if lv<10 and not self.settings['cookies']:
                self.log(skin+': below level 10; cookies are disabled.');return False
            search=find_text(lines,'Search')
            if search is None:
                # The search field stays in a known location after text is entered.
                search_xy=getattr(self,'food_search',None)
            else:
                search_xy=search.center;self.food_search=search_xy
            if search_xy is None:
                raise RuntimeError('Food search control not recognized.')
            # Cookies are only used if their normal Feed button becomes enabled.
            choices=foods if lv>=10 else [None]
            consumed=False
            for food in choices:
                self.inputs.click(*search_xy)
                self.inputs.text(food['name'] if food else '')
                self.wait(.4)
                frame=self.frame()
                gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
                contours,_=cv2.findContours(cv2.Canny(gray,45,100),cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
                boxes=[]
                for contour in contours:
                    x,y,w,h=cv2.boundingRect(contour)
                    if 65<w<100 and 65<h<105 and 210<x<680 and 140<y<610:
                        center=(x+w/2,y+h/2)
                        if not any(abs(center[0]-a)<20 and abs(center[1]-b)<20 for a,b in boxes):
                            boxes.append(center)
                for x,y in sorted(boxes,key=lambda p:(round(p[1]/25),p[0])):
                    self.inputs.click(x,y);self.wait(.25)
                    detail=self.words()
                    if food and not any(normalized(l.text)==normalized(food['name']) and l.x>650 for l in detail):
                        # Do not feed an unrecognized or protected lookalike.
                        continue
                    feed=next((l for l in detail if normalized(l.text)=='feed' and l.x>650),None)
                    if not feed:
                        continue
                    fx,fy=map(round,feed.center)
                    bgr=self.frame()[max(0,fy-22):fy+22,max(0,fx-65):fx+65]
                    hsv=cv2.cvtColor(bgr,cv2.COLOR_BGR2HSV)
                    enabled=np.count_nonzero((hsv[:,:,0]>30)&(hsv[:,:,0]<95)&(hsv[:,:,1]>70))>100
                    if not enabled:
                        continue
                    self.click_line(feed,.4)
                    self.fed+=1;attempts+=1;consumed=True
                    self.log(f'Fed {food["name"] if food else "a compatible cookie"} to {skin} ({self.fed} items).')
                    break
                if consumed:
                    break
            if not consumed:
                self.log(skin+': no eligible food available.');return False
        raise RuntimeError('Feeding safety limit reached; stopped.')

    def level_queue(self):
        self.state('Auto-leveling selected Linguines')
        self.navigate('team')
        for skin in self.settings['queue']:
            lines=self.words()
            search=find_text(lines,'Search name') or find_text(lines,'Search ability')
            if search:
                self.skin_search=search.center
            if not getattr(self,'skin_search',None):
                raise RuntimeError('Team Builder search was not recognized.')
            self.inputs.click(*self.skin_search)
            self.inputs.text(skin);self.wait(.8)
            lines=self.words()
            if find_text(lines,'No skins match'):
                self.log('Skipping unowned or filtered target: '+skin);continue
            # Collection tiles are 78x78. Only select inside the Collection pane.
            gray=cv2.cvtColor(self.frame(),cv2.COLOR_BGR2GRAY)
            contours,_=cv2.findContours(cv2.Canny(gray,40,100),cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
            boxes=[]
            for c in contours:
                x,y,w,h=cv2.boundingRect(c)
                if 70<w<93 and 70<h<93 and 10<x<320 and 150<y<640:
                    p=(x+w/2,y+h/2)
                    if not any(abs(p[0]-a)<20 and abs(p[1]-b)<20 for a,b in boxes):boxes.append(p)
            opened=False
            for p in sorted(boxes,key=lambda p:(round(p[1]/25),p[0])):
                self.inputs.click(*p);self.wait(.4)
                lines=self.words()
                if not any(normalized(l.text)==normalized(skin) and l.x>350 for l in lines):
                    continue
                if find_text(lines,'Max Level'):
                    self.log('Already level 20: '+skin);opened=True;break
                button=find_text(lines,'Level Up')
                if not button:
                    continue
                self.click_line(button)
                self.level_popup(skin)
                # Outside the centered modal dismisses it normally.
                self.inputs.click(30,360);self.wait(.4)
                opened=True;break
            if not opened:
                raise RuntimeError('Could not identify the exact target '+skin+'. No food was consumed for it.')

    def run(self):
        ocr_pool = None
        trace = None
        try:
            if self.settings.get('timing_trace'):
                trace = self.settings['timing_trace'].open('w',buffering=1)
            self.inputs=Inputs(find_game(),self.stop,self.settings['dry_run'],self.log,
                               portal=self.capture,crop=self.settings['crop'])
            self.log('Starting in 3 seconds. F8 stops; changing focus pauses.')
            if self.stop.wait(3):return
            self.inputs.focus()
            if self.settings.get('navigate_first'):
                self.wait(.4);self.navigate('fish')
            if self.settings['mode']=='level':
                if self.settings['dry_run']:
                    self.log('Preview only: level queue contains '+str(len(self.settings['queue']))+' targets.');return
                self.level_queue();return
            ocr_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='fish-result')
            timing, grades = MinigameTiming(), CatchGrades()
            tested = set()
            last_ocr = last_preview = result_started = last_frame = last_grade = 0.
            ocr_job = None
            while not self.stop.is_set():
                # Recognition and grade matching can take longer than the
                # remaining hit window. Finish a reserved press first.
                if timing.deadline:
                    due = timing.wait_due(self.stop)
                    if due and not self.settings['dry_run']:
                        now = time.monotonic()
                        self.inputs.key('space')
                        grades.expect(due,1,now)
                        if trace:
                            trace.write(json.dumps({'action':due,'at':now,'done':time.monotonic()})+'\n')
                    if self.stop.is_set():
                        break
                self.inputs.check()
                frame, at = self.capture.frame(self.settings['crop'], after=last_frame)
                if frame is None:
                    self.stop.wait(.004)
                    continue
                last_frame = at
                observation = self.vision.fast(frame, timing.phase)
                kind = observation['kind']
                now = time.monotonic()
                if kind!='unknown':
                    self.last_recognized=now
                    self.state(GAME_NAMES.get(kind, {'ready':'Ready to cast','hook':'Fish is biting'}.get(kind,kind)))
                now = time.monotonic()
                keys = timing.keys(observation,at,now)
                if keys and not self.settings['dry_run']:
                    for key in keys:
                        self.inputs.key(key)
                    if trace:
                        trace.write(json.dumps({'action':kind,'keys':keys,'at':now,
                                                'done':time.monotonic()})+'\n')
                    if kind=='tile' and len(keys)==2:
                        grades.expect(kind,2,now,tuple(keys),self.vision.tile_light(frame))
                    else:
                        grades.expect(kind,len(keys),now)
                if timing.phase=='cast' and now-timing.entered>24 and timing.phase_presses==0:
                    raise RuntimeError('No reliable Great timing window on Cast for 24 seconds. Cast is still on screen.')
                if timing.deadline:
                    if trace:
                        trace.write(json.dumps({'at':at,'seen':now,'observation':observation,
                                                'feedback':{},'deadline':timing.deadline})+'\n')
                    continue
                if (at-last_grade>=.028 and timing.phase in GAME_NAMES
                        and (grades.pending or timing.phase in ('tile','ring','letter'))):
                    feedback = self.vision.grades(frame)
                    grades.observe(feedback,timing.phase,at,frame,self.vision)
                    last_grade = at
                else:
                    feedback = {}
                if trace and (kind in GAME_NAMES or feedback):
                    trace.write(json.dumps({'at':at,'seen':now,'observation':observation,
                                            'feedback':feedback,'deadline':timing.deadline})+'\n')
                if now-last_preview>.16:
                    self.preview(frame)
                    last_preview=now

                # OCR never blocks a timing frame. Results stay on screen while
                # the reader finishes, unlike notes and shrinking rings.
                lines = None
                if ocr_job and ocr_job.done():
                    if kind=='unknown':
                        lines = ocr_job.result()
                    ocr_job = None
                if kind=='unknown' and not ocr_job and now-last_ocr>.60 and now-self.last_recognized>.22:
                    ocr_job = ocr_pool.submit(self.ocr.read,frame)
                    last_ocr = now
                if lines is not None:
                    if find_text(lines,'You caught a fish') or (find_text(lines,'Sells for') and find_text(lines,'Nutrition Points')):
                        if not result_started:
                            result_started=now
                        species=identify_fish(lines)
                        action=decide_catch(species,set(self.settings['protected']),set(self.settings['food']),self.settings['leveler'])
                        if action=='unknown':
                            self.state('Reading caught fish. Waiting for a clear name.')
                            if now-result_started>12:
                                raise RuntimeError('Fish name could not be identified. Catch left on screen.')
                            continue
                        if action=='keep' and find_text(lines,'Backpack full'):
                            if not self.settings['dry_run']:
                                grades.report(self.log)
                            raise RuntimeError('Backpack full. Selected catch left on screen.')
                        name=CATALOG['fish'][species]['name']
                        self.state(f'{"Keep" if action=="keep" else "Sell"}: {name}')
                        if self.settings['dry_run']:
                            continue
                        tested.update(grades.report(self.log))
                        self.inputs.key('2' if action=='keep' else '1')
                        self.wait(.9)
                        if self.settings.get('max_catches'):
                            for _ in range(4):
                                if self.vision.fast(self.frame())['kind']=='ready':
                                    break
                                self.wait(.35)
                            else:
                                raise RuntimeError('Sent Keep, but could not verify that the game returned to Cast. Check the catch in-game.')
                        self.count+=1
                        self.kept+=action=='keep';self.sold+=action=='sell'
                        self.log(f'Catches {self.count} · kept {self.kept} · sold {self.sold}')
                        result_started=0
                        timing,grades = MinigameTiming(),CatchGrades()
                        if self.settings.get('verify_minigames') and tested == GAME_NAMES.keys():
                            self.log('Live test confirmed all-Great rounds in Cast and all four catch minigames.')
                            return
                        if self.settings.get('max_catches',0) and self.count>=self.settings['max_catches']:
                            if self.settings.get('verify_minigames'):
                                remaining = ', '.join(name for game,name in GAME_NAMES.items() if game not in tested)
                                self.log('Live test reached its catch limit. Still unverified: '+remaining)
                            else:
                                self.log('One-catch test complete. The game accepted Keep and returned to Cast.')
                            return
                        if self.settings['leveler'] and self.count%self.settings['feed_every']==0:
                            self.level_queue();self.navigate('fish')
                        continue
                    result_started=0
                if now-self.last_recognized>45:
                    grades.report(self.log)
                    raise RuntimeError('No fishing screen recognized for 45 seconds. Stopped.')
        except InterruptedError as exc:
            self.log(str(exc))
        except Exception as exc:
            self.log('Stopped: '+str(exc))
        finally:
            if trace:
                trace.close()
            if ocr_pool:
                ocr_pool.shutdown(wait=False,cancel_futures=True)
            if self.inputs:self.inputs.close()
            self.finished()
