#!/usr/bin/env python3
"""Linguine Helper: an external screen-and-keyboard fishing assistant."""
import json
import sys
import threading
import time
from pathlib import Path

import cv2
from PySide6 import QtCore, QtGui, QtWidgets as W

from capture import PortalCapture, game_frame
from engine import Worker
from vision import CATALOG, ROOT


def pixmap(image):
    rgb=cv2.cvtColor(image,cv2.COLOR_BGR2RGB)
    return QtGui.QPixmap.fromImage(QtGui.QImage(rgb.data,rgb.shape[1],rgb.shape[0],rgb.strides[0],
        QtGui.QImage.Format.Format_RGB888).copy())


class AreaPicker(W.QDialog):
    def __init__(self,frame,parent=None):
        super().__init__(parent)
        self.setWindowTitle('Select the game content — drag a rectangle')
        self.frame=frame;self.selection=None
        self.label=W.QLabel()
        self.label.setPixmap(pixmap(frame).scaled(1100,700,QtCore.Qt.AspectRatioMode.KeepAspectRatio))
        self.label.setFixedSize(self.label.pixmap().size())
        self.label.installEventFilter(self)
        self.rubber=W.QRubberBand(W.QRubberBand.Shape.Rectangle,self.label)
        layout=W.QVBoxLayout(self)
        layout.addWidget(W.QLabel('Drag around the 16:9 game content. Exclude the title bar, window borders, and black side bars.'))
        layout.addWidget(self.label)
        buttons=W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Ok|W.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);layout.addWidget(buttons)
    def eventFilter(self,obj,event):
        if obj is self.label:
            if event.type()==QtCore.QEvent.Type.MouseButtonPress:
                self.origin=event.position().toPoint();self.rubber.setGeometry(QtCore.QRect(self.origin,QtCore.QSize()));self.rubber.show()
            elif event.type()==QtCore.QEvent.Type.MouseMove and self.rubber.isVisible():
                self.rubber.setGeometry(QtCore.QRect(self.origin,event.position().toPoint()).normalized())
            elif event.type()==QtCore.QEvent.Type.MouseButtonRelease and self.rubber.isVisible():
                rect=self.rubber.geometry().intersected(self.label.rect())
                self.selection=[rect.left()/self.label.width(),rect.top()/self.label.height(),
                    (rect.right()+1)/self.label.width(),(rect.bottom()+1)/self.label.height()]
                return True
        return super().eventFilter(obj,event)


class Signals(QtCore.QObject):
    log=QtCore.Signal(str)
    done=QtCore.Signal()
    preview=QtCore.Signal(object)


class Main(W.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('Linguine Helper • fishing + leveling')
        self.resize(1040,850)
        self.capture=None;self.worker=None;self.crop=None;self.signals=Signals()
        self.last_debug_frame=0.
        self.signals.log.connect(self.log);self.signals.done.connect(self.worker_done)
        self.signals.preview.connect(self.on_preview)
        self.setStyleSheet('''QWidget {background:#151b28;color:#edf1fa;font-size:14px;}
          QPushButton {background:#2a3750;border:1px solid #465874;border-radius:7px;padding:8px 12px;}
          QPushButton:hover {background:#364b68;} QPushButton:disabled {color:#7f8a9c;}
          QLineEdit,QListWidget,QTableWidget,QTextEdit,QComboBox,QSpinBox {background:#0e1420;border:1px solid #33435c;padding:4px;}
          QHeaderView::section {background:#253249;padding:6px;} QTabBar::tab {padding:10px 20px;}
          QCheckBox {spacing:8px;} QGroupBox {border:1px solid #33435c;border-radius:8px;margin-top:12px;padding-top:12px;}
        ''')
        central=W.QWidget();self.setCentralWidget(central);layout=W.QVBoxLayout(central)
        heading=W.QLabel('Linguine Helper');heading.setStyleSheet('font-size:26px;font-weight:700;');layout.addWidget(heading)
        layout.addWidget(W.QLabel('Recognizes the screen and uses normal game controls. F8 stops; switching away from the game pauses.'))
        row=W.QHBoxLayout();layout.addLayout(row)
        self.connect_btn=W.QPushButton('1 · Connect screen + controls');row.addWidget(self.connect_btn)
        self.connect_btn.clicked.connect(self.connect_capture)
        self.area_btn=W.QPushButton('2 · Select game area');row.addWidget(self.area_btn);self.area_btn.clicked.connect(self.choose_area)
        self.dry=W.QCheckBox('Preview only — send no inputs');self.dry.setChecked(True);row.addWidget(self.dry)
        tabs=W.QTabWidget();layout.addWidget(tabs,1)
        fish_tab=W.QWidget();tabs.addTab(fish_tab,'Fish rules');f=W.QVBoxLayout(fish_tab)
        f.addWidget(W.QLabel('Keep = protected collection fish. Feed = keep for the optional leveler. Everything else is sold.'))
        search=W.QLineEdit();search.setPlaceholderText('Search fish by name or rarity…');f.addWidget(search)
        search.textChanged.connect(self.filter_fish)
        bulk=W.QHBoxLayout();f.addLayout(bulk)
        for title,callback in [('Keep all',lambda:self.bulk('keep')),('Keep none',lambda:self.bulk('none')),
            ('Feed all unprotected',lambda:self.bulk('food'))]:
            btn=W.QPushButton(title);btn.clicked.connect(callback);bulk.addWidget(btn)
        self.fish=W.QTableWidget(len(CATALOG['fish']),4)
        self.fish.setHorizontalHeaderLabels(['Fish species','Rarity / nutrition','Keep & protect','Feed'])
        self.fish.horizontalHeader().setSectionResizeMode(0,W.QHeaderView.ResizeMode.Stretch)
        self.fish.setColumnWidth(1,150);self.fish.setColumnWidth(2,135);self.fish.setColumnWidth(3,75)
        self.fish.verticalHeader().hide();f.addWidget(self.fish)
        self.keep_boxes=[];self.food_boxes=[]
        for i,fish in enumerate(CATALOG['fish']):
            item=W.QTableWidgetItem(fish['name'])
            item.setFlags(item.flags()&~QtCore.Qt.ItemFlag.ItemIsEditable)
            item.setIcon(QtGui.QIcon(str(ROOT/f'assets/Thumbs/Fish/Fish{i+1}.png')))
            self.fish.setItem(i,0,item)
            info=W.QTableWidgetItem(f'{fish["rarity"]} · {fish["np"]} NP')
            info.setFlags(info.flags()&~QtCore.Qt.ItemFlag.ItemIsEditable);self.fish.setItem(i,1,info)
            keep=W.QCheckBox();keep.setChecked(True);food=W.QCheckBox()
            self.fish.setCellWidget(i,2,keep);self.fish.setCellWidget(i,3,food)
            self.keep_boxes.append(keep);self.food_boxes.append(food)
            keep.toggled.connect(lambda checked,j=i:self.exclusive(j,'keep',checked))
            food.toggled.connect(lambda checked,j=i:self.exclusive(j,'food',checked))
        level_tab=W.QWidget();tabs.addTab(level_tab,'Auto-leveler');l=W.QVBoxLayout(level_tab)
        self.leveler=W.QCheckBox('Automatically visit Team Builder and level the queue between fishing batches')
        l.addWidget(self.leveler)
        desc=W.QLabel('Uses only owned fish marked Feed. Keep/protected fish are never fed. Stops at level 20.\n'
            'Targets below level 10 are skipped unless cookie feeding is enabled. Unknown screens stop the bot.')
        desc.setWordWrap(True);l.addWidget(desc)
        self.cookies=W.QCheckBox('Also use compatible owned cookies to reach level 10');l.addWidget(self.cookies)
        form=W.QFormLayout();l.addLayout(form)
        self.interval=W.QSpinBox();self.interval.setRange(1,50);self.interval.setValue(10);form.addRow('Feed after this many catches:',self.interval)
        self.location=W.QComboBox()
        for loc in CATALOG['locations']:
            self.location.addItem(f'{loc["name"]} · {loc["continent"]} · difficulty {loc["difficulty"]}',loc['name'])
        self.location.setCurrentIndex(next(i for i,r in enumerate(CATALOG['locations']) if r['name']=='Lake Trofie'))
        form.addRow('Return to this fishing spot:',self.location)
        addrow=W.QHBoxLayout();l.addLayout(addrow)
        self.skin=W.QComboBox();self.skin.setEditable(True);self.skin.addItems(CATALOG['skins'])
        self.skin.completer().setFilterMode(QtCore.Qt.MatchFlag.MatchContains)
        addrow.addWidget(self.skin,1)
        add=W.QPushButton('Add target');add.clicked.connect(self.add_target);addrow.addWidget(add)
        self.queue=W.QListWidget();l.addWidget(self.queue,1)
        qrow=W.QHBoxLayout();l.addLayout(qrow)
        remove=W.QPushButton('Remove selected');remove.clicked.connect(lambda:self.queue.takeItem(self.queue.currentRow()));qrow.addWidget(remove)
        clear=W.QPushButton('Clear queue');clear.clicked.connect(self.queue.clear);qrow.addWidget(clear)
        l.addWidget(W.QLabel('In-game Collection filters must show the target. The bot verifies the exact name before feeding.'))
        preview_tab=W.QWidget();tabs.addTab(preview_tab,'Live preview');pv=W.QVBoxLayout(preview_tab)
        self.preview_label=W.QLabel('Connect screen sharing, then select the game area.');self.preview_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        pv.addWidget(self.preview_label)
        controls=W.QHBoxLayout();layout.addLayout(controls)
        self.start=W.QPushButton('Start fishing');self.start.setStyleSheet('background:#217a65;font-weight:700;')
        self.start.clicked.connect(lambda:self.start_worker('fish'));controls.addWidget(self.start)
        self.test_start=W.QPushButton('Test one catch')
        self.test_start.setToolTip('Catch and keep a single fish, then stop. The leveler stays off.')
        self.test_start.clicked.connect(lambda:self.start_worker('test'));controls.addWidget(self.test_start)
        self.level_start=W.QPushButton('Run leveler only');self.level_start.clicked.connect(lambda:self.start_worker('level'));controls.addWidget(self.level_start)
        self.stop_btn=W.QPushButton('Stop · F8');self.stop_btn.clicked.connect(self.stop_worker);controls.addWidget(self.stop_btn)
        self.status=W.QLabel('Stopped');layout.addWidget(self.status)
        self.logs=W.QTextEdit();self.logs.setReadOnly(True);self.logs.setMaximumHeight(135);layout.addWidget(self.logs)
        self.timer=QtCore.QTimer(self);self.timer.timeout.connect(self.poll_capture);self.timer.start(350)
        self.load_settings()
        self.test_minigames='--test-minigames' in sys.argv
        self.test_current='--test-current' in sys.argv
        self.test_pending='--test-once' in sys.argv or self.test_minigames or self.test_current
        if self.test_pending or '--restore-area' in sys.argv:
            try:self.crop=json.loads((ROOT/'settings.json').read_text()).get('crop')
            except (OSError,ValueError):pass
        self.log('Start in Preview only to check recognition. Uncheck it when you want normal gameplay inputs.')

    def exclusive(self,i,kind,checked):
        if checked:
            (self.food_boxes if kind=='keep' else self.keep_boxes)[i].setChecked(False)

    def bulk(self,kind):
        for i in range(len(self.keep_boxes)):
            if kind=='keep':self.keep_boxes[i].setChecked(True)
            elif kind=='none':self.keep_boxes[i].setChecked(False)
            elif not self.keep_boxes[i].isChecked() and CATALOG['fish'][i]['np']>0:self.food_boxes[i].setChecked(True)

    def filter_fish(self,text):
        for i,fish in enumerate(CATALOG['fish']):
            self.fish.setRowHidden(i,text.lower() not in (fish['name']+' '+fish['rarity']).lower())

    def add_target(self):
        name=self.skin.currentText()
        if name in CATALOG['skins'] and name not in [self.queue.item(i).text() for i in range(self.queue.count())]:
            self.queue.addItem(name)

    @QtCore.Slot(str)
    def log(self,text):
        self.status.setText(text);self.logs.append(text)
        print(text,flush=True)
        if '--diagnostic' in sys.argv:
            folder=ROOT/'.runtime';folder.mkdir(exist_ok=True)
            (folder/'status.json').write_text(json.dumps({'status':text,'crop':self.crop,'time':time.time()}))

    def connect_capture(self):
        if self.worker:
            self.log('Stop the bot before reconnecting capture.');return
        if self.capture:self.capture.close()
        self.capture=PortalCapture(self.signals.log.emit)
        self.capture.start();self.log('Choose the game monitor and allow keyboard/pointer controls in the desktop dialog.')

    def choose_area(self):
        try:
            if self.worker:raise RuntimeError('Stop the bot before changing the game area.')
            if not self.capture:raise RuntimeError('Connect screen sharing first.')
            picker=AreaPicker(self.capture.frame(),self)
            if picker.exec()==W.QDialog.DialogCode.Accepted and picker.selection:
                self.crop=picker.selection
                image=self.capture.frame();h,w=image.shape[:2]
                ratio=(self.crop[2]-self.crop[0])*w/((self.crop[3]-self.crop[1])*h)
                if abs(ratio-16/9)>.07:
                    self.crop=None
                    raise RuntimeError('That area is not the game’s 16:9 content. Exclude borders and black bars, then select again.')
                game_frame(image,self.crop)
                self.log('Game area selected. Keep the game window in this position and size.')
                (ROOT/'settings.json').write_text(json.dumps(self.settings(),indent=2))
        except Exception as exc:self.log(str(exc))

    def settings(self):
        return {'crop':self.crop,'protected':[i for i,b in enumerate(self.keep_boxes) if b.isChecked()],
            'food':[i for i,b in enumerate(self.food_boxes) if b.isChecked()],
            'queue':[self.queue.item(i).text() for i in range(self.queue.count())],
            'cookies':self.cookies.isChecked(),'leveler':self.leveler.isChecked(),
            'feed_every':self.interval.value(),'location':self.location.currentData(),'dry_run':self.dry.isChecked()}

    def start_worker(self,mode):
        if self.worker:return
        try:
            if not self.capture or self.crop is None:raise RuntimeError('Connect sharing and select the game area first.')
            settings=self.settings()
            game_frame(self.capture.frame(),self.crop)
            (ROOT/'settings.json').write_text(json.dumps(settings,indent=2))
            settings['mode']='fish' if mode in ('test','grade-test','current-test') else mode
            if mode in ('test','grade-test','current-test'):
                settings.update(dry_run=False,leveler=False,location='Linguine Lake',
                                navigate_first=mode!='current-test',
                                max_catches=1,protected=[fish['id'] for fish in CATALOG['fish']])
                if mode=='grade-test':
                    settings.update(max_catches=10,verify_minigames=True)
                if mode=='current-test' and '--diagnostic' in sys.argv:
                    settings['timing_trace'] = ROOT/'.runtime'/'timing.jsonl'
            if mode=='level' or settings['leveler']:
                if not settings['queue']:raise RuntimeError('Add at least one Linguine to the leveler queue.')
                if not settings['food'] and not settings['cookies']:raise RuntimeError('Mark food fish as Feed, or enable cookie feeding.')
            self.worker=Worker(self.capture,settings,self.signals.log.emit,self.signals.preview.emit,self.signals.done.emit)
            self.start.setEnabled(False);self.level_start.setEnabled(False);self.test_start.setEnabled(False)
            threading.Thread(target=self.worker.run,daemon=True).start()
        except Exception as exc:self.log(str(exc))

    def stop_worker(self):
        if self.worker:self.worker.stop.set();self.log('Stopping…')

    @QtCore.Slot()
    def worker_done(self):
        self.worker=None;self.start.setEnabled(True);self.level_start.setEnabled(True);self.test_start.setEnabled(True)

    def poll_capture(self):
        if self.capture and not self.worker:
            try:
                image=self.capture.frame()
                if self.crop:image=game_frame(image,self.crop)
                self.on_preview(image)
                if self.test_pending and self.crop:
                    self.test_pending=False
                    if self.test_minigames:
                        self.log('Checking live grades in each minigame. This test keeps up to ten catches.')
                        self.start_worker('grade-test')
                    elif self.test_current:
                        self.log('Checking one catch at the open fishing spot, with feeding off.')
                        self.start_worker('current-test')
                    else:
                        self.log('Running one normal catch with Keep rules; feeding is disabled.')
                        self.start_worker('test')
            except RuntimeError:pass

    @QtCore.Slot(object)
    def on_preview(self,image):
        self.preview_label.setPixmap(pixmap(image).scaled(920,510,QtCore.Qt.AspectRatioMode.KeepAspectRatio))
        if '--diagnostic' in sys.argv and self.worker and self.crop is not None and time.monotonic()-self.last_debug_frame>1:
            folder=ROOT/'.runtime';folder.mkdir(exist_ok=True)
            cv2.imwrite(str(folder/'frame.png'),image)
            self.last_debug_frame=time.monotonic()

    def load_settings(self):
        try:
            settings=json.loads((ROOT/'settings.json').read_text())
            # Capture geometry must be calibrated for every new sharing session.
            for i in range(len(self.keep_boxes)):
                self.keep_boxes[i].setChecked(i in settings['protected'])
                self.food_boxes[i].setChecked(i in settings['food'])
            self.queue.addItems(settings.get('queue',[]))
            self.cookies.setChecked(settings.get('cookies',False))
            self.leveler.setChecked(settings.get('leveler',False))
            self.interval.setValue(settings.get('feed_every',10))
            self.location.setCurrentIndex(self.location.findData(settings.get('location','Lake Trofie')))
        except (OSError,KeyError,ValueError):pass

    def closeEvent(self,event):
        self.stop_worker()
        if self.capture:self.capture.close()
        super().closeEvent(event)


if __name__=='__main__':
    app=W.QApplication(sys.argv)
    main=Main();main.show()
    if '--connect' in sys.argv:
        QtCore.QTimer.singleShot(600,main.connect_capture)
    sys.exit(app.exec())
