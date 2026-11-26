"""Visual recognition, using packaged game artwork and visible text only."""
import csv
import difflib
import io
import json
import re
import subprocess
import os
import shutil
from zipfile import ZipFile
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
if not (ROOT/'assets/manifest.json').is_file():
    with ZipFile(ROOT/'assets.zip') as archive:
        for name in archive.namelist():
            target = (ROOT/'assets'/name).resolve()
            if not target.is_relative_to((ROOT/'assets').resolve()):
                raise RuntimeError('Invalid asset archive path.')
        archive.extractall(ROOT/'assets')
CATALOG = json.loads((ROOT / 'catalog.json').read_text())


def normalized(text):
    return re.sub(r'[^a-z0-9]', '', text.lower())


@dataclass
class Line:
    text: str
    x: int
    y: int
    w: int
    h: int
    @property
    def center(self):
        return self.x + self.w / 2, self.y + self.h / 2


class OCR:
    def read(self, image):
        ok, png = cv2.imencode('.png', image)
        if not ok:
            raise RuntimeError('Could not prepare image for text recognition.')
        executable = os.environ.get('TESSERACT_CMD') or shutil.which('tesseract')
        if executable is None:
            candidates = [Path('/opt/homebrew/bin/tesseract'), Path('/usr/local/bin/tesseract'),
                          Path(os.environ.get('ProgramFiles', 'C:/Program Files'))/'Tesseract-OCR/tesseract.exe']
            executable = next((str(path) for path in candidates if path.is_file()), None)
        if executable is None:
            raise RuntimeError('Install Tesseract OCR and restart the helper, or set TESSERACT_CMD.')
        result = subprocess.run([executable, 'stdin', 'stdout', '--tessdata-dir',
            str(ROOT/'assets/ocr'), '-l', 'eng', '--psm', '11', '-c', 'tessedit_create_tsv=1'],
            input=png.tobytes(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=8, check=True)
        groups = {}
        for row in csv.DictReader(io.StringIO(result.stdout.decode()), delimiter='\t', quoting=csv.QUOTE_NONE):
            if not row.get('text', '').strip() or float(row['conf']) < 35:
                continue
            key = tuple(row[k] for k in ['page_num', 'block_num', 'par_num', 'line_num'])
            groups.setdefault(key, []).append(row)
        lines = []
        for rows in groups.values():
            x = min(int(r['left']) for r in rows)
            y = min(int(r['top']) for r in rows)
            right = max(int(r['left'])+int(r['width']) for r in rows)
            bottom = max(int(r['top'])+int(r['height']) for r in rows)
            lines.append(Line(' '.join(r['text'] for r in rows), x, y, right-x, bottom-y))
        return sorted(lines, key=lambda line: (line.y, line.x))


def find_text(lines, text, exact=False):
    needle = normalized(text)
    for line in lines:
        value = normalized(line.text)
        if value == needle or (not exact and needle in value):
            return line
    return None


def find_fishing_card_button(frame, lines, location, ocr):
    """Read the small Go Fishing button separately from the busy map."""
    titles = [line for line in lines if find_text([line], location) and line.y < 650]
    if not titles:
        return None
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    green = cv2.inRange(hsv, (38, 55, 65), (95, 255, 245))
    _, _, boxes, _ = cv2.connectedComponentsWithStats(green)
    for x, y, width, height, area in boxes[1:]:
        if not (100 <= width <= 335 and 18 <= height <= 65 and area > width * height * .65):
            continue
        if not any(x <= title.center[0] <= x + width and 20 <= y - title.y <= 150 for title in titles):
            continue
        button = frame[y:y + height, x:x + width]
        for scale in (1, 2, 3):
            sample = button if scale == 1 else cv2.resize(
                button, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            if find_text(ocr.read(sample), 'Go fishing here', exact=True):
                return Line('Go fishing here', int(x), int(y), int(width), int(height))
    return None


def identify_fish(lines):
    # Match only complete OCR lines in the result's left column. Generic "Fish"
    # must not match a word in "You caught a fish" or the modifier column.
    lines = [l for l in lines if 200 < l.center[0] < 610 and 180 < l.y < 600]
    candidates = []
    for i, line in enumerate(lines):
        for n in range(1, 4):
            group = lines[i:i+n]
            if len(group) != n or any(abs(a.x-b.x) > 160 or b.y-a.y > 65 for a,b in zip(group, group[1:])):
                continue
            text = normalized(' '.join(l.text for l in group))
            for fish in CATALOG['fish']:
                name = normalized(fish['name'])
                score = difflib.SequenceMatcher(None, text, name).ratio()
                if text == name:
                    candidates.append((1.0, len(name), fish['id']))
                elif len(name) >= 9 and score >= .91:
                    candidates.append((score, len(name), fish['id']))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    best = candidates[0]
    other = next((c for c in candidates if c[2] != best[2]), None)
    if best[0] < 1 and other and best[0] - other[0] < .045:
        return None
    return best[2]


class Templates:
    def __init__(self):
        self.cache = {}
        self.scaled = {}
    def image(self, name):
        if name not in self.cache:
            image = cv2.imread(str(ROOT / 'assets' / name), cv2.IMREAD_UNCHANGED)
            if image is None:
                raise RuntimeError('Missing recognition artwork: ' + name)
            self.cache[name] = image
        return self.cache[name]

    def match(self, frame, name, widths, roi=None):
        x0,y0,x1,y1 = roi or (0,0,frame.shape[1],frame.shape[0])
        area = frame[y0:y1,x0:x1]
        source = self.image(name)
        best = (0., (0.,0.), 0)
        for width in widths:
            w = int(width); h = round(source.shape[0] * w / source.shape[1])
            if w < 3 or h < 5 or h > area.shape[0] or w > area.shape[1]:
                continue
            cache_key=(name,w,h)
            if cache_key not in self.scaled:
                template = cv2.resize(source, (w,h), interpolation=cv2.INTER_AREA)
                mask = template[:,:,3] if template.shape[2] == 4 else None
                if mask is not None:
                    mask = (mask > 180).astype(np.uint8)*255
                self.scaled[cache_key]=(template,mask)
            template,mask=self.scaled[cache_key]
            result = cv2.matchTemplate(area, template[:,:,:3], cv2.TM_CCORR_NORMED, mask=mask)
            result[~np.isfinite(result)] = 0
            _, score, _, loc = cv2.minMaxLoc(result)
            if score > best[0]:
                best = score, (loc[0]+w/2+x0, loc[1]+h/2+y0), w
        return best


class FishingVision:
    def __init__(self):
        self.templates = Templates()
        self.flash_columns = np.r_[380:474,806:910]
        self.tile_flashes = {}
        for lane, center in zip('123',(537,640,743)):
            sprite = self.templates.image(f'new{lane}great.png').astype(np.float32)
            rgb = cv2.resize(sprite[:,:,:3]*(sprite[:,:,3:4]/255),(414,73))
            line = np.zeros((1280,3),np.float32)
            line[center-207:center+207] = rgb[34:39].mean(axis=0)
            self.tile_flashes[lane] = line[self.flash_columns]
        self.grade_templates = {}
        for grade in ('Great', 'Alright', 'Bad'):
            source = self.templates.image(f'Bar/{grade}.png')
            self.grade_templates[grade] = []
            for width in range(90, 145, 3):
                height = round(width * source.shape[0] / source.shape[1])
                sprite = cv2.resize(source, (width,height), interpolation=cv2.INTER_AREA)
                self.grade_templates[grade].append((sprite[:,:,:3].copy(), (sprite[:,:,3]>220).astype(np.uint8)))

    def bar(self, frame):
        # Easy bars devote most of their width to green and yellow targets.
        # Check the combined strip, then confirm the vertical selector artwork.
        best = None
        for kind, y, width, scale in [('cast',432,589,589/1297),('speed',446,666,666/2297)]:
            x0 = round(640-width/2)
            area = cv2.cvtColor(frame[y-9:y+10,x0:x0+width], cv2.COLOR_BGR2HSV)
            green = ((area[:,:,0]>35)&(area[:,:,0]<90)&(area[:,:,1]>110)&(area[:,:,2]>100))
            red = (((area[:,:,0]<12)|(area[:,:,0]>170))&(area[:,:,1]>120)&(area[:,:,2]>85))
            yellow = ((area[:,:,0]>=18)&(area[:,:,0]<=37)&(area[:,:,1]>125)&(area[:,:,2]>100))
            rows = np.flatnonzero(((red|yellow|green).sum(axis=1)>width*.66)
                                  & ((red|yellow).sum(axis=1)>width*.065)
                                  & ((green|yellow).sum(axis=1)>6))
            if len(rows)<3:
                continue
            row = int(np.median(rows))
            g = green[max(0,row-3):row+4].mean(axis=0)>.6
            gx = np.flatnonzero(g)
            target_columns = np.flatnonzero(
                (green|yellow)[max(0,row-3):row+4].mean(axis=0)>.6)
            if len(target_columns)<8:
                continue
            # Confirm the thin selector with its own artwork instead of
            # confusing it with the bar outline or background scenery.
            # The selector is solid black. The thin stroke is 115 px high
            # for Cast and 73 px for Speed Bar at this normalized viewport.
            sh = round(253*scale)
            x_start, x_end = x0-8, x0+width+8
            pixels = frame[y-sh//2+3:y+sh//2-2,x_start:x_end]
            stroke = (pixels.max(axis=2)<31).mean(axis=0)
            black = np.flatnonzero(stroke>.87)
            if len(black)==0:
                continue
            runs = np.split(black,np.flatnonzero(np.diff(black)>1)+1)
            colored = (red|yellow|green).mean(axis=0)>.6
            runs = [run for run in runs if 1<=len(run)<=11
                    and colored[max(0,run[0]-13):max(0,run[0]-8)].any()
                    and colored[max(0,run[-1]-7):max(0,run[-1]-2)].any()]
            if not runs:
                continue
            selector = max(runs, key=lambda run: stroke[run].mean())
            sx = x_start+float(selector.mean())
            if kind=='speed':
                # Reject the taller Cast selector when the colored strip
                # happens to fill enough of the Speed Bar search region.
                x = round(sx)
                if (frame[y-sh//2-12:y-sh//2-5,x].max(axis=1)<31).mean()>.7:
                    continue
            strip_left, strip_right = target_columns[[0,-1]]
            strip_width = strip_right-strip_left
            if strip_width>len(target_columns)+13:
                continue
            center = x0+(strip_left+strip_right)/2
            if len(gx)>=5:
                green_center = x0+(gx[0]+gx[-1])/2
                if abs(green_center-center)>max(8,strip_width*.12):
                    continue
                green_width = gx[-1]-gx[0]+1
            elif kind=='cast' and strip_width<70:
                # At the hardest cast the black selector covers most of the
                # green stripe. The yellow band still gives its center.
                green_width = 9
            else:
                continue
            hit = abs(sx-center) <= max(2,green_width*.33)
            score = float(stroke[selector].mean())
            observation = {'kind':kind,'hit':bool(hit),'confidence':score,
                           'target':(float(center-green_width/2),float(center+green_width/2)),
                           'strip_width':float(strip_width), 'selector':sx}
            if best is None or score>best['confidence']:
                best = observation
        return best

    def tiles(self, small, hsv):
        notes = []
        board_lanes = 0
        for lane,x,hue in zip(range(1,4),(268,320,371),(62,92,2)):
            button = hsv[299:356,x-22:x+22]
            saturated = (abs(button[:,:,0].astype(np.int16)-hue)<6) & (button[:,:,1]>135)
            board_lanes += np.count_nonzero(saturated)>420
            score,pos,_ = self.templates.match(small,f'tile_atlas{lane}.png',(45,46,47),
                                              (x-27,273,x+27,360))
            if score>.971:
                notes.append((str(lane),pos[1]*2,score))
        if notes or board_lanes==3:
            return {'kind':'tile','notes':notes,'confidence':max((n[2] for n in notes),default=.98)}
        return None

    def tile_light(self, frame):
        # Great draws a colored additive flash beneath the buttons. Its wings
        # extend beyond the board, away from the notes and the grade word.
        return np.median(frame[644:655,self.flash_columns],axis=0).astype(np.float32)

    def tile_greats(self, baseline, frame, lanes):
        visible = self.tile_light(frame)
        strengths = np.array([0.,.19,.28,.39,.52,.68,.83],np.float32)
        first,second = lanes
        predicted = np.minimum(255.,baseline
            + strengths[:,None,None,None]*self.tile_flashes[first][None,None,:,:]
            + strengths[None,:,None,None]*self.tile_flashes[second][None,None,:,:])
        errors = np.abs(predicted-visible).mean(axis=(2,3))
        i,j = np.unravel_index(errors.argmin(),errors.shape)
        residual = errors[i,j]
        if residual>12:
            return set()
        confirmed = set()
        if i>=2 and errors[0].min()-residual>2.5:
            confirmed.add(first)
        if j>=2 and errors[:,0].min()-residual>2.5:
            confirmed.add(second)
        return confirmed

    def grades(self, frame):
        # The feedback is centered at y=40% and briefly grows past its
        # resting size. Match the artwork at the center of that animation.
        area = cv2.resize(frame[226:350,342:938],(149,31),interpolation=cv2.INTER_AREA)
        grades = {}
        for grade,templates in self.grade_templates.items():
            for sprite,mask in templates:
                h,w = mask.shape
                if h>area.shape[0]:
                    continue
                x,y=(area.shape[1]-w)//2,(area.shape[0]-h)//2
                window = area[max(0,y-2):y+h+3,max(0,x-2):x+w+3]
                result = cv2.matchTemplate(window,sprite,cv2.TM_CCORR_NORMED,mask=mask)
                score = float(np.max(np.nan_to_num(result,nan=0.,posinf=0.)))
                if score>.963 and score>grades.get(grade,(0,0))[0]:
                    grades[grade] = (score,w)
        return grades

    def fast(self, frame, phase=None):
        small = cv2.resize(frame,(640,360),interpolation=cv2.INTER_AREA)
        hsv_small = cv2.cvtColor(small,cv2.COLOR_BGR2HSV)
        if phase=='tile':
            tile = self.tiles(small,hsv_small)
            if tile:
                return tile
        bar = self.bar(frame)
        if bar:
            return bar
        if phase!='tile':
            tile = self.tiles(small,hsv_small)
            if tile:
                return tile
        # Letter sprites are 22% of viewport height, then pulse up to 13%.
        best = (0.,None)
        letter_scores={letter:0. for letter in 'LINGUE'}
        green=((hsv_small[:,:,0]>53)&(hsv_small[:,:,0]<71)&
               (hsv_small[:,:,1]>95)&(hsv_small[:,:,2]>55)).astype(np.uint8)
        n,_,stats,_=cv2.connectedComponentsWithStats(green)
        for x,y,w,h,area in stats[1:]:
            if not (50<w<100 and 50<h<100 and area>400 and .74<w/h<1.35):continue
            roi=(max(0,x-14),max(0,y-14),min(640,x+w+14),min(360,y+h+14))
            for letter in 'LINGUE':
                score, pos, _ = self.templates.match(small,letter+'green.png',range(79,91,2),roi)
                letter_scores[letter]=max(letter_scores[letter],score)
                if score>best[0]: best=(score,(letter,pos))
        second=sorted(letter_scores.values(),reverse=True)[1]
        if best[0]>.97 and best[0]-second>.025:
            letter,pos = best[1]
            return {'kind':'letter','key':letter.lower(),'position':pos,'confidence':best[0]}
        # A selector ring shrinks over concentric coloured circles. Detect
        # near-unit ring scale; no key is sent from a timer alone.
        white=((hsv_small[:,:,1]<60)&(hsv_small[:,:,2]>180)).astype(np.uint8)
        contours,_=cv2.findContours(white,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        score,pos,diameter=0.,(0,0),0
        for contour in contours:
            x,y,w,h=cv2.boundingRect(contour)
            if not (72<w<161 and 72<h<161 and .88<w/h<1.12):continue
            width = round((w+h)/2/.921)
            match=self.templates.match(small,'g2selectorring.png',range(width-3,width+4),
                (max(0,x-12),max(0,y-12),min(640,x+w+12),min(360,y+h+12)))
            if match[0]>score:score,pos,diameter=match
        if score>.925:
            x,y=round(pos[0]*2),round(pos[1]*2)
            patch=frame[max(0,y-100):min(720,y+100),max(0,x-100):min(1280,x+100)]
            hsv=cv2.cvtColor(patch,cv2.COLOR_BGR2HSV)
            if np.count_nonzero((hsv[:,:,1]>110)&(hsv[:,:,0]>25)&(hsv[:,:,0]<100))>100:
                return {'kind':'ring','diameter':diameter*2,'position':(x,y),'confidence':score}
        # Cast is wider than Hook in the game. Search close to the screen center
        # and account for the game's idle animation and viewport size limits.
        for name, kind, widths, roi in (
            ('Bar/CastButton.png', 'ready', range(88, 133, 3), (245, 225, 395, 277)),
            ('catchbutton.png', 'hook', range(67, 94, 2), (266, 250, 374, 300)),
        ):
            score, _position, _width = self.templates.match(small, name, widths, roi)
            if score > .975:
                return {'kind':kind,'confidence':score}
        return {'kind':'unknown','confidence':0}
