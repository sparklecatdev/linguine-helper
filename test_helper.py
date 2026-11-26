"""Offline image/guard tests; never sends input to the game."""
import threading
import time
from unittest.mock import patch

import cv2
import numpy as np
import pytest

from capture import Inputs, PortalCapture, game_frame
from engine import CatchGrades, MinigameTiming, Worker, decide_catch
from vision import FishingVision, Line, identify_fish


@pytest.fixture(scope='module')
def vision():
    return FishingVision()


def background():
    return np.full((720,1280,3),35,np.uint8)


def paste(frame,image,center,width):
    height=round(image.shape[0]*width/image.shape[1])
    image=cv2.resize(image,(width,height),interpolation=cv2.INTER_AREA)
    x,y=round(center[0]-width/2),round(center[1]-height/2)
    roi=frame[y:y+height,x:x+width]
    alpha=image[:,:,3:4]/255 if image.shape[2]==4 else np.ones((height,width,1))
    roi[:]=(image[:,:,:3]*alpha+roi*(1-alpha)).astype(np.uint8)


def test_unknown_does_not_guess(vision):
    assert vision.fast(background())['kind']=='unknown'


@pytest.mark.parametrize('letter',list('LINGUE'))
def test_recognizes_each_letter_sprite(vision,letter):
    frame=background();paste(frame,vision.templates.image(letter+'green.png'),(850,250),158)
    observation=vision.fast(frame)
    assert observation['kind']=='letter'
    assert observation['key']==letter.lower()


@pytest.mark.parametrize('lane',[1,2,3])
def test_hits_moving_tile_only_at_target(vision,lane):
    x=640+(lane-2)*102.6
    frame=background();paste(frame,vision.templates.image(f'tile_atlas{lane}.png'),(x,649),91)
    observation=vision.fast(frame)
    assert observation['kind']=='tile'
    assert MinigameTiming().keys(observation,10,10)==[str(lane)]
    frame=background();paste(frame,vision.templates.image(f'tile_atlas{lane}.png'),(x,440),91)
    assert vision.fast(frame)['kind']!='tile'


def test_simultaneous_tiles_and_duplicate_frames(vision):
    frame=background()
    for lane,x in ((1,537),(3,743)):
        paste(frame,vision.templates.image(f'tile_atlas{lane}.png'),(x,639),92)
    observation=vision.fast(frame)
    timing=MinigameTiming()
    assert timing.keys(observation,10,10.006)==['1','3']
    assert timing.keys(observation,10,10.016)==[]
    assert MinigameTiming().keys(observation,10,10.09)==[]


def test_fast_tiles_cross_together_between_capture_frames():
    timing=MinigameTiming()
    before={'kind':'tile','notes':[('2',599,1.),('3',599,1.)]}
    crossing={'kind':'tile','notes':[('2',626,1.),('3',626,1.)]}
    assert timing.keys(before,10,10.006)==[]
    assert timing.keys(crossing,10.045,10.057)==['2','3']


def test_repeated_letter_is_pressed_again_at_its_new_position():
    timing=MinigameTiming()
    first={'kind':'letter','key':'e','position':(150,150)}
    second={**first,'position':(370,150)}
    assert timing.keys(first,10,10.01)==['e']
    assert timing.keys(first,10.18,10.19)==[]
    assert timing.keys(second,10.24,10.25)==['e']


def test_grade_readout_does_not_certify_unverified_hits(vision):
    frame=background()
    paste(frame,vision.templates.image('Bar/Great.png'),(640,288),468)
    grades=CatchGrades()
    grades.expect('tile',2,10)
    grades.observe(vision.grades(frame),'tile',10.14)
    assert grades.counts['tile']=={'Great':1,'unverified':1}
    assert grades.report(lambda _log: None)==set()


@pytest.mark.parametrize('lanes',[('1','2'),('1','3'),('2','3')])
def test_separate_tile_flashes_confirm_simultaneous_greats(vision,lanes):
    frame=background()
    baseline=vision.tile_light(frame)
    sample=frame.copy()
    for lane in lanes:
        x={'1':537,'2':640,'3':743}[lane]
        sprite=vision.templates.image(f'new{lane}great.png').astype(np.float32)
        flash=cv2.resize(sprite[:,:,:3]*sprite[:,:,3:4]/255.,(414,38))
        patch=sample[630:668,x-207:x+207]
        patch[:]=np.minimum(255.,patch+flash*.52)
    assert vision.tile_greats(baseline,sample,lanes)==set(lanes)
    grades=CatchGrades()
    grades.expect('tile',2,10,lanes,baseline)
    grades.observe({'Great':(.99,120)},'tile',10.14,sample,vision)
    assert grades.counts['tile']['Great']==2
    assert grades.counts['tile']['unverified']==0


def test_absent_tile_flash_does_not_certify_second_lane(vision):
    frame=background()
    baseline=vision.tile_light(frame)
    frame[644:655,vision.flash_columns]=np.minimum(255.,baseline+vision.tile_flashes['3']*.68)
    assert vision.tile_greats(baseline,frame,('2','3'))=={'3'}


def test_casts_only_when_selector_overlaps_green(vision):
    frame=background()
    cv2.rectangle(frame,(346,390),(934,480),(10,10,220),-1)
    cv2.rectangle(frame,(590,390),(690,480),(40,215,30),-1)
    paste(frame,vision.templates.image('Bar/Selector.png'),(640,439),6)
    observation=vision.bar(frame)
    assert observation and observation['hit']
    frame=background()
    cv2.rectangle(frame,(346,390),(934,480),(10,10,220),-1)
    cv2.rectangle(frame,(590,390),(690,480),(40,215,30),-1)
    paste(frame,vision.templates.image('Bar/Selector.png'),(780,439),6)
    assert not vision.bar(frame)['hit']


def test_easy_bar_with_a_wide_green_target(vision):
    frame=background()
    cv2.rectangle(frame,(346,390),(934,480),(125,125,250),-1)
    cv2.rectangle(frame,(350,395),(750,475),(20,230,235),-1)
    cv2.rectangle(frame,(380,395),(710,475),(20,215,30),-1)
    paste(frame,vision.templates.image('Bar/Selector.png'),(850,436),6)
    observation=vision.bar(frame)
    assert observation['kind']=='cast'
    assert not observation['hit']


def test_speed_bar_recognizes_shorter_selector(vision):
    frame=background()
    cv2.rectangle(frame,(307,415),(972,477),(10,10,220),-1)
    cv2.rectangle(frame,(590,415),(690,477),(40,215,30),-1)
    paste(frame,vision.templates.image('Bar/Selector.png'),(640,446),4)
    observation=vision.bar(frame)
    assert observation['kind']=='speed'
    assert observation['hit']
    timing=MinigameTiming()
    assert timing.keys(observation,10,10)==[]
    assert timing.keys(observation,10.4,10.4)==['space']


@pytest.mark.parametrize('asset,kind,width,y',[
    ('catchbutton.png','hook',150,547),
    ('Bar/CastButton.png','ready',205,504),
    ('Bar/CastButton.png','ready',248,504),
])
def test_recognizes_game_buttons(vision,asset,kind,width,y):
    frame=background();paste(frame,vision.templates.image(asset),(640,y),width)
    assert vision.fast(frame)['kind']==kind


def test_ring_at_target_scale(vision):
    frame=background()
    cv2.circle(frame,(800,350),96,(20,210,20),-1)
    paste(frame,vision.templates.image('g2selectorring.png'),(800,350),212)
    observation=vision.fast(frame)
    assert observation['kind']=='ring'
    assert MinigameTiming().keys(observation,10,10)==['space']


def test_ring_waits_for_great_zone(vision):
    frame=background()
    cv2.circle(frame,(800,350),96,(20,210,20),-1)
    paste(frame,vision.templates.image('g2selectorring.png'),(800,350),278)
    observation=vision.fast(frame)
    assert observation['kind']=='ring'
    assert MinigameTiming().keys(observation,10,10.01)==[]


def test_shrinking_ring_uses_visible_motion_to_hit_the_center():
    timing=MinigameTiming()
    first={'kind':'ring','diameter':290.,'position':(857,168)}
    middle={**first,'diameter':270.}
    last={**first,'diameter':250.}
    assert timing.keys(first,10,10.01)==[]
    assert timing.keys(middle,10.02,10.031)==[]
    assert timing.deadline is None
    assert timing.keys(last,10.04,10.048)==[]
    assert timing.due(10.052) is None
    assert timing.due(10.054)=='ring'
    assert timing.due(10.055) is None


def test_narrow_bar_schedules_between_frames():
    timing=MinigameTiming()
    first={'kind':'cast','selector':545,'target':(580,590),'strip_width':43,'hit':False}
    second={**first,'selector':585,'target':(594,604)}
    assert timing.keys(first,11.,11.005)==[]
    assert timing.keys(first,11.34,11.346)==[]
    assert timing.keys(second,11.38,11.3805)==[]
    assert timing.due(11.379) is None
    assert timing.due(11.382)=='cast'


def test_reserved_ring_press_runs_before_another_screen_read():
    timing=MinigameTiming()
    timing.phase='ring'
    timing.deadline=('ring',10.038,10.045)
    readings=iter((10.011,10.039))
    stop=threading.Event()
    with patch.object(stop,'wait',return_value=False) as wait:
        assert timing.wait_due(stop,clock=lambda: next(readings))=='ring'
    assert wait.call_args.args[0]==pytest.approx(.027)
    assert timing.deadline is None


def test_cancelled_reserved_press_sends_no_key():
    timing=MinigameTiming()
    timing.phase='ring'
    timing.deadline=('ring',10.038,10.045)
    stop=threading.Event()
    stop.set()
    assert timing.wait_due(stop,clock=lambda:10.03) is None


def test_result_requires_exact_species_not_word_fish_in_heading():
    assert identify_fish([Line('Nice!!! You caught a fish!!',300,180,400,30)]) is None
    assert identify_fish([Line('Fish i drew',310,390,200,35)])==115
    assert identify_fish([Line('Gold Fish',310,390,200,35)])==1


def test_unreadable_cast_never_clicks_back(vision):
    worker=Worker(None, {'location':'Linguine Lake'}, log=lambda _message:None)
    worker.frame=background
    worker.wait=lambda _seconds:None
    worker.vision=vision
    worker.ocr.read=lambda _frame:[
        Line('Back',35,14,65,28),
        Line('Linguine Lake · Difficulty 1',490,12,280,30),
    ]
    with pytest.raises(RuntimeError, match='Could not recognize Cast'):
        worker.navigate('fish')


def test_protection_wins_and_unknown_never_sells():
    assert decide_catch(115,{115},{115},True)=='keep'
    assert decide_catch(1,set(),{1},True)=='keep'
    assert decide_catch(1,set(),{1},False)=='sell'
    assert decide_catch(None,set(),set(),False)=='unknown'


def test_focus_loss_prevents_input():
    inputs=Inputs.__new__(Inputs)
    inputs.window='42';inputs.stopped=threading.Event();inputs.emergency=lambda:False;inputs.dry_run=False
    with patch('capture.command',return_value='99') as command:
        with pytest.raises(InterruptedError):inputs.key('1')
        assert command.call_count==1


def test_moving_game_stops_before_sending_input():
    inputs=Inputs.__new__(Inputs)
    inputs.window='42'
    inputs.stopped=threading.Event()
    inputs.emergency=lambda:False
    inputs.active_window=lambda:'42'
    inputs.original_size=(1280,720)
    inputs.original_position=(10,20)
    inputs.geometry_checked=0.
    inputs.dry_run=False
    def moved_geometry():
        inputs.position=(40,20)
        return (1280,720)
    inputs.refresh_geometry=moved_geometry
    with pytest.raises(InterruptedError,match='moved or resized'):
        inputs.key('1')


def test_preview_mode_never_sends_keys():
    inputs=Inputs.__new__(Inputs)
    inputs.window='42';inputs.stopped=threading.Event();inputs.emergency=lambda:False;inputs.dry_run=True
    with patch('capture.command',return_value='42') as command:
        inputs.key('1')
        assert command.call_count==1


def test_crop_rejects_tiny_region():
    with pytest.raises(RuntimeError):game_frame(background(),[0,0,.01,.01])


def test_capture_does_not_reprocess_the_same_desktop_frame():
    portal=PortalCapture()
    portal.image=background()
    portal.at=time.monotonic()
    frame,at=portal.frame([0,0,1,1])
    assert frame.shape==(720,1280,3)
    assert portal.frame([0,0,1,1],after=at)==(None,at)


def test_native_pointer_coordinates_follow_shared_screen_crop():
    portal=PortalCapture()
    portal.logical_size=(2560,1440);portal.node=55
    calls=[];portal._notify=lambda *args:calls.append(args)
    portal.click(640,360,[.1,.2,.9,.8])
    assert calls[0][0]=='NotifyPointerMotionAbsolute'
    assert calls[0][1:]==(55,1280.,720.)
    assert calls[1][0]=='NotifyPointerButton' and calls[1][1:]==(272,1)
    assert calls[2][1:]==(272,0)


def test_preview_does_not_call_native_control_portal():
    inputs=Inputs.__new__(Inputs)
    inputs.window='42';inputs.stopped=threading.Event();inputs.emergency=lambda:False;inputs.dry_run=True
    calls=[];inputs.portal=type('Portal',(),{'key':lambda _,key:calls.append(key)})()
    with patch('capture.command',return_value='42'):inputs.key('space')
    assert not calls


def test_leveler_refuses_wrong_linguine_before_spending():
    worker=Worker(None,{'food':[1],'protected':[],'cookies':False})
    worker.words=lambda:[Line('Wrong Linguine',240,100,250,20),
                         Line('Feed This Linguine Fish to Level It Up!',240,150,500,20)]
    with pytest.raises(RuntimeError,match='verify the selected Linguine'):
        worker.level_popup('Linguine With A Fedora')


def test_leveler_does_not_spend_protected_food():
    worker=Worker(None,{'food':[1],'protected':[1],'cookies':False},log=lambda _:None)
    worker.words=lambda:[Line('Linguine With A Fedora',240,100,250,20),
        Line('Level 10',900,100,100,20),Line('Feed This Linguine Fish to Level It Up!',240,150,500,20),
        Line('Search...',240,195,150,20)]
    # No Inputs object is supplied: any attempted food click would fail the test.
    assert worker.level_popup('Linguine With A Fedora') is False
