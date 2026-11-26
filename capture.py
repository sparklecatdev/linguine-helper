"""Desktop capture and guarded input. Never opens game memory or save files."""
import ctypes
import os
import subprocess
import threading
import time

import cv2
import numpy as np


def command(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL, timeout=4).strip()


def find_game():
    try:
        ids = command('xdotool', 'search', '--onlyvisible', '--name',
                      '^Silly Linguine Cat Simulator Deluxe Online$').split()
        if not ids:
            raise RuntimeError('Open the game first.')
        return ids[-1]
    except (subprocess.SubprocessError, OSError) as exc:
        raise RuntimeError('Cannot find the game. Run this launcher on your desktop, with the game open.') from exc


class Inputs:
    def __init__(self, window, stopped, dry_run=False, log=print, portal=None, crop=None):
        self.window, self.stopped, self.dry_run, self.log = str(window), stopped, dry_run, log
        self.portal,self.crop=portal,crop
        self.xlib = ctypes.CDLL('libX11.so.6')
        self.xlib.XOpenDisplay.restype = ctypes.c_void_p
        self.xlib.XQueryKeymap.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.xlib.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.display = self.xlib.XOpenDisplay(None)
        if not self.display:
            raise RuntimeError('Cannot connect to XWayland. Launch from your desktop session.')
        self.f8 = self.xlib.XKeysymToKeycode(self.display, 0xFFC5)
        self.xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        self.xlib.XDefaultRootWindow.restype = ctypes.c_ulong
        self.xlib.XInternAtom.argtypes = [ctypes.c_void_p,ctypes.c_char_p,ctypes.c_int]
        self.xlib.XInternAtom.restype = ctypes.c_ulong
        self.xlib.XGetWindowProperty.argtypes = [
            ctypes.c_void_p,ctypes.c_ulong,ctypes.c_ulong,ctypes.c_long,ctypes.c_long,
            ctypes.c_int,ctypes.c_ulong,ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int),ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong),ctypes.POINTER(ctypes.c_void_p)]
        self.xlib.XFree.argtypes = [ctypes.c_void_p]
        self.root = self.xlib.XDefaultRootWindow(self.display)
        self.active_atom = self.xlib.XInternAtom(self.display,b'_NET_ACTIVE_WINDOW',1)
        self.refresh_geometry()
        self.original_size=(round(self.scale*1280+2*self.offset[0]),round(self.scale*720+2*self.offset[1]))
        self.original_position = self.position
        self.geometry_checked=0.

    def refresh_geometry(self):
        values = dict(line.split('=', 1) for line in command(
            'xdotool', 'getwindowgeometry', '--shell', self.window).splitlines())
        w, h = int(values['WIDTH']), int(values['HEIGHT'])
        self.position = (int(values['X']), int(values['Y']))
        self.scale = min(w / 1280, h / 720)
        self.offset = ((w - self.scale * 1280) / 2, (h - self.scale * 720) / 2)
        return w, h

    def emergency(self):
        keys = ctypes.create_string_buffer(32)
        self.xlib.XQueryKeymap(self.display, keys)
        return bool(keys.raw[self.f8 // 8] & (1 << (self.f8 % 8)))

    def active_window(self):
        if getattr(self,'active_atom',0):
            type_id, size = ctypes.c_ulong(), ctypes.c_int()
            count, leftover = ctypes.c_ulong(), ctypes.c_ulong()
            data = ctypes.c_void_p()
            try:
                result = self.xlib.XGetWindowProperty(
                    self.display,self.root,self.active_atom,0,1,0,33,
                    ctypes.byref(type_id),ctypes.byref(size),ctypes.byref(count),
                    ctypes.byref(leftover),ctypes.byref(data))
                if result==0 and data and size.value==32 and count.value==1:
                    return str(ctypes.cast(data,ctypes.POINTER(ctypes.c_ulong))[0])
            finally:
                if data:
                    self.xlib.XFree(data)
        return command('xdotool','getactivewindow')

    def check(self):
        if self.stopped.is_set() or self.emergency():
            raise InterruptedError('Stopped with F8.')
        if self.active_window() != self.window:
            raise InterruptedError('Paused: the game lost focus. Return to the helper and press Start again.')
        if hasattr(self,'original_size') and time.monotonic()-self.geometry_checked>1:
            self.geometry_checked=time.monotonic()
            if self.refresh_geometry()!=self.original_size or self.position!=self.original_position:
                raise InterruptedError('The game was moved or resized. Select its content area again before restarting.')

    def focus(self):
        command('xdotool', 'windowactivate', '--sync', self.window)
        self.refresh_geometry()

    def key(self, key):
        self.check()
        if not self.dry_run:
            if getattr(self,'portal',None):self.portal.key(key)
            else:command('xdotool', 'key', '--clearmodifiers', key)

    def click(self, x, y):
        self.check()
        if not 0 <= x < 1280 or not 0 <= y < 720:
            raise RuntimeError('Refusing a click outside the calibrated game area.')
        if not self.dry_run:
            if getattr(self,'portal',None):
                self.portal.click(x,y,self.crop)
                return
            px = round(self.offset[0] + x * self.scale)
            py = round(self.offset[1] + y * self.scale)
            command('xdotool', 'mousemove', '--window', self.window, str(px), str(py), 'click', '1')

    def text(self, value):
        self.check()
        if not self.dry_run:
            if getattr(self,'portal',None):
                self.portal.text(value)
                return
            command('xdotool', 'key', '--clearmodifiers', 'ctrl+a')
            self.check()
            command('xdotool', 'type', '--clearmodifiers', '--delay', '10', '--', value)

    def close(self):
        if self.display:
            self.xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
            self.xlib.XCloseDisplay(self.display)
            self.display = None


class PortalCapture:
    """User-approved PipeWire screen sharing through the desktop portal."""
    def __init__(self, status=print):
        self.status = status
        self.lock = threading.Lock()
        self.image, self.at, self.error = None, 0, None
        self.ready = threading.Event()
        self.loop = self.pipeline = self.session = None
        self.fd = None

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            import dbus
            import gi
            from dbus.mainloop.glib import DBusGMainLoop
            gi.require_version('Gst', '1.0')
            from gi.repository import GLib, Gst
            DBusGMainLoop(set_as_default=True)
            self.bus = dbus.SessionBus(private=True)
            self.loop = GLib.MainLoop()
            self.portal = dbus.Interface(self.bus.get_object('org.freedesktop.portal.Desktop',
                '/org/freedesktop/portal/desktop'), 'org.freedesktop.portal.ScreenCast')
            self.remote = dbus.Interface(self.bus.get_object('org.freedesktop.portal.Desktop',
                '/org/freedesktop/portal/desktop'), 'org.freedesktop.portal.RemoteDesktop')
            sender = self.bus.get_unique_name()[1:].replace('.', '_')
            serial = 0

            def request(method, args, options, callback, interface=None):
                nonlocal serial
                serial += 1
                token = 'linguine_' + str(os.getpid()) + '_' + str(serial)
                path = '/org/freedesktop/portal/desktop/request/' + sender + '/' + token
                holder = []
                def response(code, result):
                    if holder:
                        holder[0].remove()
                    if int(code) != 0:
                        self.error = 'Screen sharing was cancelled or denied.'
                        self.ready.set()
                        self.loop.quit()
                        return
                    try:
                        callback(result)
                    except Exception as exc:
                        self.error=str(exc);self.ready.set();self.status('Screen sharing failed: '+str(exc));self.loop.quit()
                holder.append(self.bus.add_signal_receiver(response, signal_name='Response',
                    dbus_interface='org.freedesktop.portal.Request', path=path))
                opts = dbus.Dictionary(options, signature='sv')
                opts['handle_token'] = token
                getattr(interface or self.portal, method)(*args, opts)

            def session_created(result):
                self.session = str(result['session_handle'])
                request('SelectDevices',[self.session],{'types':dbus.UInt32(3)},devices_selected,self.remote)

            def devices_selected(_result):
                request('SelectSources', [self.session], {'types': dbus.UInt32(1),
                    'multiple': False, 'cursor_mode': dbus.UInt32(1)}, sources_selected)

            def sources_selected(_result):
                # The parent is optional: compositor presents its normal screen-sharing chooser.
                request('Start', [self.session, ''], {}, streaming,self.remote)

            def streaming(result):
                streams = result.get('streams', [])
                if not streams:
                    raise RuntimeError('The desktop did not return a screen stream.')
                node = int(streams[0][0])
                if int(result.get('devices',0))&3!=3:
                    raise RuntimeError('The helper needs keyboard and pointer permission for normal game controls.')
                self.node=node
                props=streams[0][1]
                self.logical_size=tuple(map(float,props.get('logical_size',props.get('size',(0,0)))))
                self.fd = self.portal.OpenPipeWireRemote(self.session,
                    dbus.Dictionary({}, signature='sv')).take()
                Gst.init(None)
                self.pipeline = Gst.parse_launch(
                    f'pipewiresrc fd={self.fd} path={node} do-timestamp=true ! '
                    'videoconvert ! video/x-raw,format=BGR ! '
                    'appsink name=frames emit-signals=true sync=false max-buffers=1 drop=true')
                sink = self.pipeline.get_by_name('frames')
                pipeline_bus=self.pipeline.get_bus()
                pipeline_bus.add_signal_watch()
                def pipeline_error(_bus,message):
                    error,debug=message.parse_error()
                    self.error='Screen stream stopped: '+str(error)
                    self.ready.set();self.status(self.error)
                pipeline_bus.connect('message::error',pipeline_error)
                def sample_received(sink):
                    received = time.monotonic()
                    sample = sink.emit('pull-sample')
                    caps = sample.get_caps().get_structure(0)
                    w, h = caps.get_value('width'), caps.get_value('height')
                    buffer = sample.get_buffer()
                    pts = sample.get_segment().to_running_time(Gst.Format.TIME,buffer.pts)
                    clock = self.pipeline.get_clock()
                    if clock and pts!=Gst.CLOCK_TIME_NONE:
                        age = (clock.get_time()-self.pipeline.get_base_time()-pts)/Gst.SECOND
                        if 0<age<.12:
                            received -= age
                    ok, mapped = buffer.map(Gst.MapFlags.READ)
                    if ok:
                        data = mapped.data
                        stride = len(data) // h
                        image = np.frombuffer(data,np.uint8).reshape(h,stride)[:, :w*3].reshape(h,w,3)
                        if not isinstance(data,bytes):
                            image = image.copy()
                        buffer.unmap(mapped)
                        with self.lock:
                            self.image, self.at = image, received
                        self.ready.set()
                    return Gst.FlowReturn.OK
                sink.connect('new-sample', sample_received)
                self.pipeline.set_state(Gst.State.PLAYING)
                self.status('Screen sharing and normal input controls connected. Select the game area in the preview.')

            request('CreateSession', [], {'session_handle_token': 'linguine_' + str(os.getpid())}, session_created,self.remote)
            self.loop.run()
        except Exception as exc:
            self.error = str(exc)
            self.ready.set()

    def frame(self, crop=None, after=None):
        if self.error:
            raise RuntimeError(self.error)
        with self.lock:
            if self.image is None or time.monotonic() - self.at > 2:
                raise RuntimeError('Waiting for a fresh screen-sharing frame.')
            image, received = self.image, self.at
        # Each sample owns a new array. Resize the selected area directly,
        # with no second copy of the entire shared desktop.
        if crop is None:
            return image.copy()
        if received == after:
            return None, received
        return game_frame(image, crop), received

    def _notify(self,method,*args):
        import dbus
        if self.error or not self.session:
            raise RuntimeError('Desktop control session is unavailable.')
        getattr(self.remote,method)(dbus.ObjectPath(self.session),dbus.Dictionary({},signature='sv'),*args)

    def key(self,key):
        import dbus
        sym={'space':32,'Return':0xFF0D,'Escape':0xFF1B}.get(key,ord(key) if len(key)==1 else None)
        if sym is None:raise RuntimeError('Unsupported keyboard control: '+key)
        self._notify('NotifyKeyboardKeysym',dbus.Int32(sym),dbus.UInt32(1))
        self._notify('NotifyKeyboardKeysym',dbus.Int32(sym),dbus.UInt32(0))

    def click(self,x,y,crop):
        import dbus
        width,height=self.logical_size
        if width<=0 or height<=0:
            with self.lock:height,width=self.image.shape[:2]
        px=(crop[0]+x/1280*(crop[2]-crop[0]))*width
        py=(crop[1]+y/720*(crop[3]-crop[1]))*height
        self._notify('NotifyPointerMotionAbsolute',dbus.UInt32(self.node),float(px),float(py))
        time.sleep(.025)
        self._notify('NotifyPointerButton',dbus.Int32(272),dbus.UInt32(1))
        self._notify('NotifyPointerButton',dbus.Int32(272),dbus.UInt32(0))

    def text(self,value):
        import dbus
        control=dbus.Int32(0xFFE3)
        self._notify('NotifyKeyboardKeysym',control,dbus.UInt32(1))
        try:self.key('a')
        finally:self._notify('NotifyKeyboardKeysym',control,dbus.UInt32(0))
        for char in value:
            sym=ord(char) if ord(char)<256 else 0x01000000|ord(char)
            self._notify('NotifyKeyboardKeysym',dbus.Int32(sym),dbus.UInt32(1))
            self._notify('NotifyKeyboardKeysym',dbus.Int32(sym),dbus.UInt32(0))

    def close(self):
        if self.pipeline:
            from gi.repository import Gst
            self.pipeline.set_state(Gst.State.NULL)
        if self.session:
            import dbus
            try:
                dbus.Interface(self.bus.get_object('org.freedesktop.portal.Desktop', self.session),
                    'org.freedesktop.portal.Session').Close()
            except dbus.DBusException:
                pass
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        if self.loop:
            self.loop.quit()


def game_frame(frame, crop):
    h, w = frame.shape[:2]
    x0, y0, x1, y1 = crop
    a, b, c, d = round(x0*w), round(y0*h), round(x1*w), round(y1*h)
    if not (0 <= a < c <= w and 0 <= b < d <= h and c-a >= 320 and d-b >= 180):
        raise RuntimeError('Select the full game content area first.')
    if abs((c-a)/(d-b)-16/9)>.07:
        raise RuntimeError('Screen selection changed. Select the game’s 16:9 content area again.')
    return cv2.resize(frame[b:d, a:c], (1280, 720), interpolation=cv2.INTER_AREA)


# Keep Linux portal behavior and use native desktop libraries elsewhere.
import sys
if sys.platform in ('win32', 'darwin'):
    from desktop_backend import DesktopCapture as PortalCapture, Inputs, find_game
