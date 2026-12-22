"""Zero-dependency WebSocket + HTTP Web Gamepad server for iPad 4 (iOS 10.3.4) & any browser.

Uses pure Python stdlib sockets + RFC 6455 WebSocket framing so GamepadServer.exe
requires no extra packages. The embedded frontend uses strict ES5 JavaScript so it
runs smoothly on Safari in iOS 10.3.4 (32-bit iPad 4) as well as modern browsers.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import socket
import struct
import sys
import threading
import time
from pathlib import Path

from server import PacketProcessor

from protocol import GamepadPacket, PacketType, TransportMode, monotonic_us

logger = logging.getLogger(__name__)

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
DEFAULT_WEB_PORT = 8080


def resource_path(filename: str) -> Path:
    """Resolve bundled data file path in source or PyInstaller --onefile mode."""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    else:
        base = Path(__file__).resolve().parent
    return base / filename


WEB_GAMEPAD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Gamepad">
<link rel="apple-touch-icon" href="/icon.png">
<link rel="icon" type="image/png" href="/icon.png">
<title>Gamepad Bridge</title>
<style>
  html, body {
    margin: 0; padding: 0; width: 100%; height: 100%;
    overflow: hidden; background: #0a0f18; color: #eaf1fa;
    font-family: -apple-system, Helvetica Neue, Arial, sans-serif;
    -webkit-user-select: none; user-select: none;
    -webkit-touch-callout: none; touch-action: none;
  }
  #bg {
    position: fixed; top: 0; left: 0; right: 0; bottom: 0;
    background: -webkit-radial-gradient(20% 70%, circle, rgba(51,214,250,0.13), transparent 45%),
                -webkit-radial-gradient(82% 70%, circle, rgba(108,122,255,0.14), transparent 45%),
                -webkit-linear-gradient(top, #090d14, #111826);
    background: radial-gradient(circle at 20% 70%, rgba(51,214,250,0.13), transparent 45%),
                radial-gradient(circle at 82% 70%, rgba(108,122,255,0.14), transparent 45%),
                linear-gradient(180deg, #090d14, #111826);
  }
  #hud {
    position: fixed; top: 10px; left: 50%;
    -webkit-transform: translateX(-50%); transform: translateX(-50%);
    z-index: 30; display: -webkit-flex; display: flex;
    -webkit-align-items: center; align-items: center;
    background: rgba(16, 22, 34, 0.86);
    border: 1px solid rgba(255,255,255,0.16);
    border-radius: 999px; padding: 5px 12px;
    box-shadow: 0 6px 20px rgba(0,0,0,0.45);
    white-space: nowrap;
  }
  #hud img { width: 22px; height: 22px; border-radius: 6px; margin-right: 7px; }
  .pill {
    font-size: 12px; font-weight: 700; padding: 4px 10px; border-radius: 999px;
    margin-right: 8px; background: rgba(255,190,59,0.18); color: #ffbe3b;
  }
  .pill.ok { background: rgba(46,224,144,0.2); color: #2ee090; }
  .pill.err { background: rgba(255,92,108,0.22); color: #ff5c6c; }
  .hbtn {
    background: rgba(255,255,255,0.1); color: #eaf1fa;
    border: 1px solid rgba(255,255,255,0.18); border-radius: 999px;
    padding: 4px 10px; font-size: 12px; font-weight: 600; margin-left: 6px;
  }
  .hbtn.active { background: #33d6fa; color: #051118; border-color: #33d6fa; }
  #rtt { font-size: 11px; color: #8fa1ba; font-family: monospace; margin-right: 4px; }

  #canvas { position: fixed; top: 0; left: 0; right: 0; bottom: 0; z-index: 10; }
  .ctrl {
    position: absolute;
    -webkit-transform: translate(-50%, -50%); transform: translate(-50%, -50%);
    box-sizing: border-box;
  }
  .editing .ctrl {
    outline: 2px dashed rgba(51,214,250,0.55);
    outline-offset: 4px; border-radius: 14px;
  }
  .editing .ctrl.sel { outline: 2px solid #33d6fa; }

  /* Analog Stick */
  .stick {
    width: 150px; height: 150px; border-radius: 50%;
    background: rgba(255,255,255,0.05);
    border: 2px solid rgba(255,255,255,0.18);
    box-shadow: inset 0 4px 18px rgba(0,0,0,0.45);
  }
  .stick .knob {
    position: absolute; width: 64px; height: 64px; border-radius: 50%;
    left: 50%; top: 50%; margin-left: -32px; margin-top: -32px;
    background: -webkit-radial-gradient(35% 30%, circle, rgba(255,255,255,0.32), rgba(28,36,52,0.95));
    background: radial-gradient(circle at 35% 30%, rgba(255,255,255,0.32), rgba(28,36,52,0.95));
    border: 2px solid rgba(255,255,255,0.34);
    text-align: center; line-height: 60px; font-weight: 700; font-size: 16px; color: #b8c8dc;
  }
  .stick.on { border-color: rgba(51,214,250,0.75); }
  .stick.on .knob { border-color: #33d6fa; color: #ffffff; box-shadow: 0 0 18px rgba(51,214,250,0.65); }

  /* D-pad */
  .dpad {
    width: 144px; height: 144px; border-radius: 50%;
    background: rgba(255,255,255,0.05);
    border: 2px solid rgba(255,255,255,0.16);
  }
  .dpad .dp {
    position: absolute; width: 46px; height: 46px; border-radius: 10px;
    background: rgba(255,255,255,0.09); border: 1px solid rgba(255,255,255,0.16);
    text-align: center; line-height: 44px; font-size: 20px; color: #c7d6e9; font-weight: 700;
  }
  .dpad .dp.on { background: rgba(51,214,250,0.42); border-color: #33d6fa; color: #fff; }
  .dp-u { left: 49px; top: 8px; }
  .dp-d { left: 49px; bottom: 8px; }
  .dp-l { left: 8px; top: 49px; }
  .dp-r { right: 8px; top: 49px; }

  /* Face Buttons */
  .face {
    width: 164px; height: 164px; border-radius: 50%;
    background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.10);
  }
  .fb {
    position: absolute; width: 54px; height: 54px; border-radius: 50%;
    text-align: center; line-height: 50px; font-size: 22px; font-weight: 800;
    background: rgba(255,255,255,0.08); border: 2px solid rgba(255,255,255,0.35);
  }
  .fb-y { left: 55px; top: 4px; color: #ffbe3b; border-color: rgba(255,190,59,0.65); }
  .fb-b { right: 4px; top: 55px; color: #ff5c6c; border-color: rgba(255,92,108,0.65); }
  .fb-a { left: 55px; bottom: 4px; color: #2ee090; border-color: rgba(46,224,144,0.65); }
  .fb-x { left: 4px; top: 55px; color: #33d6fa; border-color: rgba(51,214,250,0.65); }
  .fb.on { color: #fff !important; -webkit-transform: scale(0.91); transform: scale(0.91); box-shadow: 0 0 18px currentColor; background: rgba(51,214,250,0.42); }
  .fb-y.on { background: rgba(255,190,59,0.5); }
  .fb-b.on { background: rgba(255,92,108,0.5); }
  .fb-a.on { background: rgba(46,224,144,0.5); }

  /* Shoulders & Triggers */
  .sh {
    width: 118px; height: 48px; border-radius: 14px;
    background: rgba(255,255,255,0.08); border: 2px solid rgba(255,255,255,0.2);
    text-align: center; line-height: 44px; font-weight: 800; font-size: 16px; color: #e2ecf8;
  }
  .sh.on { background: rgba(51,214,250,0.42); border-color: #33d6fa; color: #fff; box-shadow: 0 0 14px rgba(51,214,250,0.55); }

  /* Start / Select */
  .mp {
    width: 92px; height: 36px; border-radius: 999px;
    background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.22);
    text-align: center; line-height: 34px; font-weight: 700; font-size: 12px; color: #d5e2f2;
  }
  .mp.on { background: rgba(51,214,250,0.45); border-color: #33d6fa; color: #fff; }

  #editbar {
    display: none; position: fixed; bottom: 14px; left: 50%;
    -webkit-transform: translateX(-50%); transform: translateX(-50%);
    z-index: 40; background: rgba(15,21,33,0.92);
    border: 1px solid rgba(255,255,255,0.2); border-radius: 16px;
    padding: 8px 14px; white-space: nowrap;
  }
  #editbar.show { display: block; }
  #editbar span { font-size: 12px; color: #8fa1ba; margin-right: 8px; }
</style>
</head>
<body>
<div id="bg"></div>
<div id="hud">
  <img src="/icon.png" alt="Logo">
  <span id="status" class="pill">Connecting</span>
  <span id="rtt">-- ms</span>
  <button id="lblBtn" class="hbtn">Xbox</button>
  <button id="editBtn" class="hbtn">Edit</button>
  <button id="recBtn" class="hbtn">Reconnect</button>
</div>

<div id="canvas">
  <div id="c-l2" class="ctrl sh" data-id="l2">L2</div>
  <div id="c-l1" class="ctrl sh" data-id="l1">L1</div>
  <div id="c-r2" class="ctrl sh" data-id="r2">R2</div>
  <div id="c-r1" class="ctrl sh" data-id="r1">R1</div>
  <div id="c-select" class="ctrl mp" data-id="select">SELECT</div>
  <div id="c-start" class="ctrl mp" data-id="start">START</div>
  <div id="c-dpad" class="ctrl dpad" data-id="dpad">
    <div id="dp-u" class="dp dp-u">&#9650;</div>
    <div id="dp-d" class="dp dp-d">&#9660;</div>
    <div id="dp-l" class="dp dp-l">&#9664;</div>
    <div id="dp-r" class="dp dp-r">&#9654;</div>
  </div>
  <div id="c-ls" class="ctrl stick" data-id="ls"><div id="knob-l" class="knob">L</div></div>
  <div id="c-rs" class="ctrl stick" data-id="rs"><div id="knob-r" class="knob">R</div></div>
  <div id="c-face" class="ctrl face" data-id="face">
    <div id="fb-y" class="fb fb-y">Y</div>
    <div id="fb-b" class="fb fb-b">B</div>
    <div id="fb-a" class="fb fb-a">A</div>
    <div id="fb-x" class="fb fb-x">X</div>
  </div>
</div>

<div id="editbar">
  <span id="selName">Drag any button</span>
  <button id="szDown" class="hbtn">Size -</button>
  <button id="szUp" class="hbtn">Size +</button>
  <button id="rstLayout" class="hbtn">Reset</button>
  <button id="doneEdit" class="hbtn active">Done</button>
</div>

<script>
(function() {
  var BTN = {
    UP: 0x0001, DOWN: 0x0002, LEFT: 0x0004, RIGHT: 0x0008,
    START: 0x0010, BACK: 0x0020, LB: 0x0100, RB: 0x0200,
    A: 0x1000, B: 0x2000, X: 0x4000, Y: 0x8000
  };
  var DEFAULTS = {
    l2: { x: 0.11, y: 0.17, s: 1.0 },
    l1: { x: 0.11, y: 0.30, s: 1.0 },
    r2: { x: 0.89, y: 0.17, s: 1.0 },
    r1: { x: 0.89, y: 0.30, s: 1.0 },
    select: { x: 0.42, y: 0.22, s: 1.0 },
    start: { x: 0.58, y: 0.22, s: 1.0 },
    dpad: { x: 0.14, y: 0.62, s: 1.05 },
    ls: { x: 0.31, y: 0.74, s: 1.05 },
    rs: { x: 0.69, y: 0.74, s: 1.0 },
    face: { x: 0.86, y: 0.64, s: 1.05 }
  };

  var layout = loadLayout();
  var selectedId = 'face';
  var editMode = false;
  var usePS = false;
  var seq = 0;
  var ws = null;
  var wsReady = false;
  var activeTouches = {};
  var editDrag = null;
  var lastStateJson = '';

  var state = { buttons: 0, lt: 0, rt: 0, lx: 0, ly: 0, rx: 0, ry: 0 };

  function loadLayout() {
    var out = {};
    var k;
    for (k in DEFAULTS) {
      if (DEFAULTS.hasOwnProperty(k)) {
        out[k] = { x: DEFAULTS[k].x, y: DEFAULTS[k].y, s: DEFAULTS[k].s };
      }
    }
    try {
      var raw = localStorage.getItem('gp_web_layout_v1');
      if (raw) {
        var parsed = JSON.parse(raw);
        for (k in parsed) {
          if (out.hasOwnProperty(k) && parsed[k]) {
            out[k].x = clamp(parsed[k].x, 0.05, 0.95);
            out[k].y = clamp(parsed[k].y, 0.10, 0.94);
            out[k].s = clamp(parsed[k].s, 0.6, 1.8);
          }
        }
      }
    } catch (e) {}
    return out;
  }

  function saveLayout() {
    try { localStorage.setItem('gp_web_layout_v1', JSON.stringify(layout)); } catch (e) {}
  }

  function clamp(v, lo, hi) { return v < lo ? lo : (v > hi ? hi : v); }

  function applyLayout() {
    var k, el, cfg;
    for (k in layout) {
      if (!layout.hasOwnProperty(k)) continue;
      el = document.getElementById('c-' + k);
      if (!el) continue;
      cfg = layout[k];
      el.style.left = (cfg.x * 100) + '%';
      el.style.top = (cfg.y * 100) + '%';
      el.style.webkitTransform = 'translate(-50%,-50%) scale(' + cfg.s + ')';
      el.style.transform = 'translate(-50%,-50%) scale(' + cfg.s + ')';
      if (editMode && selectedId === k) {
        el.className = el.className.replace(' sel', '') + ' sel';
      } else {
        el.className = el.className.replace(' sel', '');
      }
    }
  }

  function setStatus(text, cls) {
    var el = document.getElementById('status');
    el.innerHTML = text;
    el.className = 'pill ' + (cls || '');
  }

  function connectWS() {
    if (ws) { try { ws.close(); } catch (e) {} ws = null; }
    wsReady = false;
    setStatus('Connecting', '');
    var proto = window.location.protocol === 'https:' ? 'wss://' : 'ws://';
    try {
      ws = new WebSocket(proto + window.location.host + '/ws');
    } catch (e) {
      setStatus('WS Error', 'err');
      return;
    }
    ws.onopen = function() {
      wsReady = true;
      setStatus('Connected', 'ok');
      sendPacket('hello');
    };
    ws.onclose = function() {
      wsReady = false;
      setStatus('Offline', 'err');
      resetAll();
      setTimeout(function() { if (!wsReady) connectWS(); }, 2000);
    };
    ws.onerror = function() {
      wsReady = false;
      setStatus('No Reply', 'err');
    };
    ws.onmessage = function(ev) {
      try {
        var msg = JSON.parse(ev.data);
        if (msg.type === 'pong' && msg.ts_ms) {
          var rtt = Math.max(0, Date.now() - msg.ts_ms);
          document.getElementById('rtt').innerHTML = rtt + 'ms';
        }
      } catch (e) {}
    };
  }

  function sendPacket(type) {
    seq = (seq + 1) >>> 0;
    var payload = {
      type: type || 'state',
      seq: seq,
      ts_ms: Date.now(),
      buttons: state.buttons,
      lt: state.lt,
      rt: state.rt,
      lx: state.lx,
      ly: state.ly,
      rx: state.rx,
      ry: state.ry
    };
    var txt = JSON.stringify(payload);
    if (wsReady && ws && ws.readyState === 1) {
      try { ws.send(txt); return; } catch (e) {}
    }
    if (type === 'state' || type === 'reset') {
      try {
        var xhr = new XMLHttpRequest();
        xhr.open('POST', '/api/state', true);
        xhr.setRequestHeader('Content-Type', 'application/json');
        xhr.send(txt);
      } catch (e) {}
    }
  }

  function setClass(id, on) {
    var el = document.getElementById(id);
    if (!el) return;
    if (on) {
      if (el.className.indexOf(' on') === -1) el.className += ' on';
    } else {
      el.className = el.className.replace(/ on/g, '');
    }
  }

  function hitControl(x, y) {
    var best = null, bestD = 99999, k, el, r, cx, cy, pad, d;
    for (k in layout) {
      if (!layout.hasOwnProperty(k)) continue;
      el = document.getElementById('c-' + k);
      if (!el) continue;
      r = el.getBoundingClientRect();
      pad = 14;
      if (x >= r.left - pad && x <= r.right + pad && y >= r.top - pad && y <= r.bottom + pad) {
        cx = (r.left + r.right) * 0.5;
        cy = (r.top + r.bottom) * 0.5;
        d = Math.sqrt((x - cx) * (x - cx) + (y - cy) * (y - cy));
        if (d < bestD) { bestD = d; best = k; }
      }
    }
    return best;
  }

  function recompute() {
    var b = 0, lt = 0, rt = 0, lx = 0, ly = 0, rx = 0, ry = 0;
    var key, t, el, r, cx, cy, dx, dy, dist, rad, ang;
    for (key in activeTouches) {
      if (!activeTouches.hasOwnProperty(key)) continue;
      t = activeTouches[key];
      el = document.getElementById('c-' + t.id);
      if (!el) continue;
      r = el.getBoundingClientRect();
      cx = (r.left + r.right) * 0.5;
      cy = (r.top + r.bottom) * 0.5;
      dx = t.x - cx;
      dy = t.y - cy;

      if (t.id === 'ls' || t.id === 'rs') {
        rad = Math.max(24, r.width * 0.36);
        dist = Math.sqrt(dx * dx + dy * dy);
        var scale = dist > rad ? (rad / dist) : 1.0;
        var nx = (dx * scale) / rad;
        var ny = (-dy * scale) / rad;
        if (t.id === 'ls') {
          lx = Math.round(nx * 32767); ly = Math.round(ny * 32767);
        } else {
          rx = Math.round(nx * 32767); ry = Math.round(ny * 32767);
        }
      } else if (t.id === 'dpad') {
        var dead = r.width * 0.12;
        if (dy < -dead) b |= BTN.UP;
        if (dy > dead) b |= BTN.DOWN;
        if (dx < -dead) b |= BTN.LEFT;
        if (dx > dead) b |= BTN.RIGHT;
      } else if (t.id === 'face') {
        dist = Math.sqrt(dx * dx + dy * dy);
        if (dist > r.width * 0.12) {
          ang = Math.atan2(dy, dx);
          if (ang >= -Math.PI * 0.75 && ang < -Math.PI * 0.25) b |= BTN.Y;
          else if (ang >= -Math.PI * 0.25 && ang < Math.PI * 0.25) b |= BTN.B;
          else if (ang >= Math.PI * 0.25 && ang < Math.PI * 0.75) b |= BTN.A;
          else b |= BTN.X;
        }
      } else if (t.id === 'l1') { b |= BTN.LB; }
      else if (t.id === 'r1') { b |= BTN.RB; }
      else if (t.id === 'l2') { lt = 255; }
      else if (t.id === 'r2') { rt = 255; }
      else if (t.id === 'select') { b |= BTN.BACK; }
      else if (t.id === 'start') { b |= BTN.START; }
    }

    state.buttons = b; state.lt = lt; state.rt = rt;
    state.lx = lx; state.ly = ly; state.rx = rx; state.ry = ry;

    // Update visuals
    setClass('dp-u', b & BTN.UP); setClass('dp-d', b & BTN.DOWN);
    setClass('dp-l', b & BTN.LEFT); setClass('dp-r', b & BTN.RIGHT);
    setClass('fb-a', b & BTN.A); setClass('fb-b', b & BTN.B);
    setClass('fb-x', b & BTN.X); setClass('fb-y', b & BTN.Y);
    setClass('c-l1', b & BTN.LB); setClass('c-r1', b & BTN.RB);
    setClass('c-l2', lt > 10); setClass('c-r2', rt > 10);
    setClass('c-select', b & BTN.BACK); setClass('c-start', b & BTN.START);
    setClass('c-ls', Math.abs(lx) > 1500 || Math.abs(ly) > 1500);
    setClass('c-rs', Math.abs(rx) > 1500 || Math.abs(ry) > 1500);

    var kl = document.getElementById('knob-l');
    var kr = document.getElementById('knob-r');
    kl.style.webkitTransform = 'translate(' + ((lx / 32767) * 38) + 'px,' + ((-ly / 32767) * 38) + 'px)';
    kl.style.transform = kl.style.webkitTransform;
    kr.style.webkitTransform = 'translate(' + ((rx / 32767) * 38) + 'px,' + ((-ry / 32767) * 38) + 'px)';
    kr.style.transform = kr.style.webkitTransform;

    var snap = b + ',' + lt + ',' + rt + ',' + lx + ',' + ly + ',' + rx + ',' + ry;
    if (snap !== lastStateJson) {
      lastStateJson = snap;
      sendPacket('state');
    }
  }

  function resetAll() {
    activeTouches = {};
    recompute();
    sendPacket('reset');
  }

  var canvas = document.getElementById('canvas');
  canvas.addEventListener('touchstart', function(e) {
    e.preventDefault();
    var i, t, id;
    if (editMode) {
      t = e.changedTouches[0];
      id = hitControl(t.clientX, t.clientY);
      if (id) {
        selectedId = id;
        document.getElementById('selName').innerHTML = 'Selected: ' + id.toUpperCase();
        editDrag = { id: id, tid: t.identifier };
        applyLayout();
      }
      return;
    }
    for (i = 0; i < e.changedTouches.length; i++) {
      t = e.changedTouches[i];
      id = hitControl(t.clientX, t.clientY);
      if (id) activeTouches[t.identifier] = { id: id, x: t.clientX, y: t.clientY };
    }
    recompute();
  }, false);

  canvas.addEventListener('touchmove', function(e) {
    e.preventDefault();
    var i, t;
    if (editMode && editDrag) {
      for (i = 0; i < e.changedTouches.length; i++) {
        t = e.changedTouches[i];
        if (t.identifier === editDrag.tid) {
          layout[editDrag.id].x = clamp(t.clientX / Math.max(1, window.innerWidth), 0.05, 0.95);
          layout[editDrag.id].y = clamp(t.clientY / Math.max(1, window.innerHeight), 0.10, 0.94);
          applyLayout();
        }
      }
      return;
    }
    for (i = 0; i < e.changedTouches.length; i++) {
      t = e.changedTouches[i];
      if (activeTouches[t.identifier]) {
        activeTouches[t.identifier].x = t.clientX;
        activeTouches[t.identifier].y = t.clientY;
      }
    }
    recompute();
  }, false);

  function endTouches(e) {
    e.preventDefault();
    if (editMode) {
      if (editDrag) { saveLayout(); editDrag = null; }
      return;
    }
    var i, t;
    for (i = 0; i < e.changedTouches.length; i++) {
      t = e.changedTouches[i];
      delete activeTouches[t.identifier];
    }
    recompute();
  }
  canvas.addEventListener('touchend', endTouches, false);
  canvas.addEventListener('touchcancel', endTouches, false);

  document.getElementById('lblBtn').addEventListener('click', function() {
    usePS = !usePS;
    this.innerHTML = usePS ? 'PS' : 'Xbox';
    document.getElementById('fb-y').innerHTML = usePS ? '&#9651;' : 'Y';
    document.getElementById('fb-b').innerHTML = usePS ? '&#9675;' : 'B';
    document.getElementById('fb-a').innerHTML = usePS ? '&times;' : 'A';
    document.getElementById('fb-x').innerHTML = usePS ? '&#9633;' : 'X';
  }, false);

  function setEdit(on) {
    editMode = on;
    resetAll();
    document.body.className = on ? 'editing' : '';
    document.getElementById('editbar').className = on ? 'show' : '';
    document.getElementById('editBtn').className = on ? 'hbtn active' : 'hbtn';
    applyLayout();
  }
  document.getElementById('editBtn').addEventListener('click', function() { setEdit(!editMode); }, false);
  document.getElementById('doneEdit').addEventListener('click', function() { saveLayout(); setEdit(false); }, false);
  document.getElementById('szUp').addEventListener('click', function() {
    layout[selectedId].s = clamp(layout[selectedId].s + 0.1, 0.6, 1.8); saveLayout(); applyLayout();
  }, false);
  document.getElementById('szDown').addEventListener('click', function() {
    layout[selectedId].s = clamp(layout[selectedId].s - 0.1, 0.6, 1.8); saveLayout(); applyLayout();
  }, false);
  document.getElementById('rstLayout').addEventListener('click', function() {
    try { localStorage.removeItem('gp_web_layout_v1'); } catch (e) {}
    layout = loadLayout(); applyLayout();
  }, false);
  document.getElementById('recBtn').addEventListener('click', function() { resetAll(); connectWS(); }, false);

  window.addEventListener('pagehide', resetAll, false);
  window.addEventListener('blur', resetAll, false);
  document.addEventListener('visibilitychange', function() { if (document.hidden) resetAll(); }, false);
  window.addEventListener('resize', applyLayout, false);

  setInterval(function() { if (wsReady) sendPacket('ping'); }, 1500);

  applyLayout();
  connectWS();
})();
</script>
</body>
</html>
"""


def _ws_accept_key(client_key: str) -> str:
    digest = hashlib.sha1((client_key.strip() + WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _ws_send_text(conn: socket.socket, text: str) -> None:
    payload = text.encode("utf-8")
    length = len(payload)
    if length < 126:
        header = bytes([0x81, length])
    elif length < 65536:
        header = struct.pack("!BBH", 0x81, 126, length)
    else:
        header = struct.pack("!BBQ", 0x81, 127, length)
    conn.sendall(header + payload)


def _ws_recv_exact(conn: socket.socket, n: int) -> bytes | None:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def _ws_recv_frame(conn: socket.socket) -> tuple[int, bytes] | None:
    hdr = _ws_recv_exact(conn, 2)
    if not hdr:
        return None
    opcode = hdr[0] & 0x0F
    masked = bool(hdr[1] & 0x80)
    length = hdr[1] & 0x7F
    if length == 126:
        ext = _ws_recv_exact(conn, 2)
        if not ext:
            return None
        (length,) = struct.unpack("!H", ext)
    elif length == 127:
        ext = _ws_recv_exact(conn, 8)
        if not ext:
            return None
        (length,) = struct.unpack("!Q", ext)
    if length > 65536:
        return None
    mask = _ws_recv_exact(conn, 4) if masked else b""
    if masked and len(mask) != 4:
        return None
    payload = _ws_recv_exact(conn, length) if length > 0 else b""
    if payload is None:
        return None
    if masked:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return opcode, payload


class WebGamepadServer:
    """HTTP + RFC 6455 WebSocket server feeding JSON packets into PacketProcessor."""

    def __init__(
        self,
        processor: PacketProcessor,
        host: str = "0.0.0.0",
        port: int = DEFAULT_WEB_PORT,
    ) -> None:
        self.processor = processor
        self.host = host
        self.port = port
        self._sock: socket.socket | None = None
        self._running = False
        self._stop_event = threading.Event()
        self._icon_bytes = self._load_icon()

    @staticmethod
    def _load_icon() -> bytes:
        p = resource_path("web_icon.png")
        try:
            if p.exists():
                return p.read_bytes()
        except OSError:
            pass
        return b""

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        sock.listen(8)
        sock.settimeout(0.25)
        self._sock = sock
        self._running = True
        logger.info(
            "Web Gamepad ready! Open Safari on iPad/iPhone at: http://<PC_IP>:%d", self.port
        )

    def serve_until_stopped(self, stop_event: threading.Event) -> None:
        self._stop_event = stop_event
        self.start()
        try:
            while self._running and not stop_event.is_set():
                self.processor.check_watchdog()
                assert self._sock is not None
                try:
                    conn, addr = self._sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                threading.Thread(
                    target=self._handle_client,
                    args=(conn, addr),
                    daemon=True,
                ).start()
        finally:
            self.stop()

    def stop(self) -> None:
        self._running = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        self.processor.sink.close()
        logger.info("Web Gamepad server stopped.")

    def _apply_json_message(
        self, data: dict[str, object], client_ip: str
    ) -> dict[str, object] | None:
        msg_type = str(data.get("type", "state")).lower()
        seq = int(data.get("seq", 0)) & 0xFFFFFFFF
        self.processor.last_client_label = f"Web: {client_ip}"
        if msg_type == "ping":
            self.processor.last_packet_time = time.monotonic()
            return {"type": "pong", "seq": seq, "ts_ms": data.get("ts_ms", 0)}
        if msg_type == "hello":
            self.processor.validator.reset()
            self.processor.sink.reset()
            self.processor.last_packet_time = time.monotonic()
            logger.info("iPad/Web client connected from %s", client_ip)
            return {"type": "pong", "seq": seq, "ts_ms": data.get("ts_ms", 0)}
        if msg_type == "reset":
            pkt = GamepadPacket.neutral(
                sequence=seq,
                transport=TransportMode.WIFI_UDP,
                packet_type=PacketType.RESET,
            )
            self.processor.handle_raw(pkt.to_json())
            return None

        pkt = GamepadPacket(
            sequence=seq,
            timestamp_us=monotonic_us(),
            buttons=int(data.get("buttons", 0)),
            left_trigger=int(data.get("lt", 0)),
            right_trigger=int(data.get("rt", 0)),
            left_stick_x=int(data.get("lx", 0)),
            left_stick_y=int(data.get("ly", 0)),
            right_stick_x=int(data.get("rx", 0)),
            right_stick_y=int(data.get("ry", 0)),
            packet_type=PacketType.STATE,
            transport=TransportMode.WIFI_UDP,
        )
        self.processor.handle_raw(pkt.to_json())
        return None

    def _send_http(
        self,
        conn: socket.socket,
        status: str,
        content_type: str,
        body: bytes,
    ) -> None:
        headers = (
            f"HTTP/1.1 {status}\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Cache-Control: no-store\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        conn.sendall(headers + body)

    def _handle_client(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        client_ip = addr[0]
        try:
            conn.settimeout(5.0)
            req_data = bytearray()
            while b"\r\n\r\n" not in req_data and len(req_data) < 16384:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                req_data.extend(chunk)
            header_end = req_data.find(b"\r\n\r\n")
            if header_end < 0:
                return
            header_text = req_data[:header_end].decode("utf-8", errors="ignore")
            body_bytes = bytes(req_data[header_end + 4 :])
            lines = header_text.split("\r\n")
            if not lines:
                return
            parts = lines[0].split(" ")
            if len(parts) < 2:
                return
            method, path = parts[0].upper(), parts[1].split("?")[0]
            headers: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            # WebSocket upgrade endpoint
            if path == "/ws" and headers.get("upgrade", "").lower() == "websocket":
                key = headers.get("sec-websocket-key", "")
                if not key:
                    self._send_http(conn, "400 Bad Request", "text/plain", b"Missing WS key")
                    return
                accept = _ws_accept_key(key)
                resp = (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode("ascii")
                conn.sendall(resp)
                self._ws_loop(conn, client_ip)
                return

            if path == "/icon.png" and self._icon_bytes:
                self._send_http(conn, "200 OK", "image/png", self._icon_bytes)
                return

            if method == "POST" and path == "/api/state":
                clen = int(headers.get("content-length", "0") or 0)
                while len(body_bytes) < clen and len(body_bytes) < 8192:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    body_bytes += chunk
                if body_bytes:
                    data = json.loads(body_bytes.decode("utf-8"))
                    if isinstance(data, dict):
                        self._apply_json_message(data, client_ip)
                self._send_http(conn, "200 OK", "application/json", b'{"ok":true}')
                return

            if path in ("/", "/index.html"):
                html = WEB_GAMEPAD_HTML.encode("utf-8")
                self._send_http(conn, "200 OK", "text/html; charset=utf-8", html)
                return

            self._send_http(conn, "404 Not Found", "text/plain", b"Not Found")
        except Exception as exc:
            logger.debug("Web client %s error: %s", client_ip, exc)
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _ws_loop(self, conn: socket.socket, client_ip: str) -> None:
        conn.settimeout(1.0)
        logger.info("WebSocket connected: %s", client_ip)
        try:
            while self._running and not self._stop_event.is_set():
                try:
                    frame = _ws_recv_frame(conn)
                except TimeoutError:
                    continue
                if frame is None:
                    break
                opcode, payload = frame
                if opcode == 0x8:  # Close
                    break
                if opcode == 0x9:  # Ping -> Pong
                    conn.sendall(bytes([0x8A, len(payload)]) + payload)
                    continue
                if opcode == 0x1:  # Text JSON
                    try:
                        data = json.loads(payload.decode("utf-8"))
                        if isinstance(data, dict):
                            reply = self._apply_json_message(data, client_ip)
                            if reply is not None:
                                _ws_send_text(conn, json.dumps(reply, separators=(",", ":")))
                    except Exception:
                        continue
        finally:
            logger.info("WebSocket disconnected: %s — resetting controller.", client_ip)
            self.processor.sink.reset()
            self.processor.validator.reset()
            self.processor.last_client_label = None
