"""Driving a real Mac app as a person does, through macOS Accessibility.

An Element is one thing on screen: a window, a button, a text field, a line
of text. Tests find them by what a person sees (role, title, label, text),
press buttons, and type with real key events sent to the app's process, so
the app never has to be in front.
"""

import time

from ApplicationServices import (AXIsProcessTrusted, AXUIElementCopyActionNames, AXUIElementCopyAttributeValue,
                                 AXUIElementCreateApplication, AXUIElementPerformAction, AXUIElementSetAttributeValue,
                                 AXValueGetValue, kAXValueCGPointType, kAXValueCGSizeType)
from Quartz import (CGEventCreateKeyboardEvent, CGEventCreateMouseEvent, CGEventKeyboardSetUnicodeString,
                    CGEventPostToPid, CGEventSetFlags, CGEventSetIntegerValueField, kCGEventFlagMaskCommand,
                    kCGEventLeftMouseDown, kCGEventLeftMouseUp, kCGMouseButtonLeft, kCGMouseEventClickState)

KEYS = {"return": (36, "\r"), "escape": (53, "\x1b"), "tab": (48, "\t"), "delete": (51, "\x7f"),
        "right": (124, ""), "left": (123, ""), "down": (125, ""), "up": (126, ""),
        "a": (0, "a"), "z": (6, "z"), "q": (12, "q"), "n": (45, "n")}


class Missing(AssertionError):
    pass


def trusted():
    return bool(AXIsProcessTrusted())


class Element:
    def __init__(self, ref, pid):
        self.ref, self.pid = ref, pid

    def __eq__(self, other):
        return isinstance(other, Element) and self.ref == other.ref

    def __hash__(self):
        return hash(self.ref)

    def get(self, name):
        err, value = AXUIElementCopyAttributeValue(self.ref, name, None)
        return value if err == 0 else None

    def text(self, name):
        value = self.get(name)
        if value is None:
            return ""
        if isinstance(value, str):
            return value
        if isinstance(value, (int, float, bool)):
            return str(int(value)) if isinstance(value, bool) else str(value)
        return str(value)

    role = property(lambda self: self.text("AXRole"))
    subrole = property(lambda self: self.text("AXSubrole"))
    title = property(lambda self: self.text("AXTitle"))
    label = property(lambda self: self.text("AXDescription"))
    value = property(lambda self: self.text("AXValue"))

    @property
    def children(self):
        return [Element(child, self.pid) for child in (self.get("AXChildren") or [])]

    @property
    def parent(self):
        ref = self.get("AXParent")
        return Element(ref, self.pid) if ref is not None else None

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()

    def matches(self, role=None, title=None, label=None, value=None, subrole=None):
        return ((role is None or self.role == role) and (title is None or self.title == title)
                and (label is None or self.label == label) and (value is None or self.value == value)
                and (subrole is None or self.subrole == subrole))

    def all(self, **match):
        return [e for e in self.walk() if e.matches(**match)]

    def first(self, **match):
        for e in self.walk():
            if e.matches(**match):
                return e
        return None

    def wait(self, seconds=20, gone=False, **match):
        """The first element that matches, once it shows up (or None once it has gone)."""
        deadline = time.time() + seconds
        while True:
            found = self.first(**match)
            if (found is None) == gone:
                return found
            if time.time() > deadline:
                raise Missing(f"{'still there' if gone else 'never appeared'} after {seconds}s: {match}")
            time.sleep(0.2)

    def texts(self):
        """Every line of text inside, in reading order."""
        return [e.value for e in self.walk() if e.role == "AXStaticText" and e.value]

    def actions(self):
        err, names = AXUIElementCopyActionNames(self.ref, None)
        return list(names or []) if err == 0 else []

    def press(self):
        err = AXUIElementPerformAction(self.ref, "AXPress")
        if err != 0:
            raise AssertionError(f"couldn't press {self.role} {self.title or self.label or self.value!r} (error {err})")

    def set(self, name, value):
        return AXUIElementSetAttributeValue(self.ref, name, value)

    def focus(self):
        self.set("AXFocused", True)
        time.sleep(0.15)

    @property
    def focused(self):
        return bool(self.get("AXFocused"))

    def frame(self):
        _, point = AXValueGetValue(self.get("AXPosition"), kAXValueCGPointType, None)
        _, size = AXValueGetValue(self.get("AXSize"), kAXValueCGSizeType, None)
        return point.x, point.y, size.width, size.height

    def center(self):
        x, y, w, h = self.frame()
        return x + w / 2, y + h / 2

    # ---- the keyboard and the mouse, sent to this element's app ----

    def type(self, text, pause=0.012):
        for ch in text:
            for down in (True, False):
                event = CGEventCreateKeyboardEvent(None, 0, down)
                CGEventKeyboardSetUnicodeString(event, len(ch.encode("utf-16-le")) // 2, ch)
                CGEventPostToPid(self.pid, event)
            time.sleep(pause)

    def key(self, name, command=False, times=1):
        code, ch = KEYS[name]
        for _ in range(times):
            for down in (True, False):
                event = CGEventCreateKeyboardEvent(None, code, down)
                CGEventKeyboardSetUnicodeString(event, 1, ch)
                if command:
                    CGEventSetFlags(event, kCGEventFlagMaskCommand)
                CGEventPostToPid(self.pid, event)
            time.sleep(0.03)

    def mouse(self, kind, point, clicks=1):
        event = CGEventCreateMouseEvent(None, kind, point, kCGMouseButtonLeft)
        CGEventSetIntegerValueField(event, kCGMouseEventClickState, clicks)
        CGEventPostToPid(self.pid, event)

    def hold(self, seconds):
        """Press the mouse on the middle of this element and keep it down."""
        point = self.center()
        self.mouse(kCGEventLeftMouseDown, point)
        time.sleep(seconds)
        self.mouse(kCGEventLeftMouseUp, point)

    def double_click(self):
        point = self.center()
        for clicks in (1, 2):
            self.mouse(kCGEventLeftMouseDown, point, clicks)
            self.mouse(kCGEventLeftMouseUp, point, clicks)
            time.sleep(0.05)

    def click(self):
        """A real click on the middle of this element, as the mouse makes one:
        it goes to whatever is on screen there, so the window must be in front."""
        from Quartz import CGEventPost, kCGEventMouseMoved, kCGHIDEventTap
        AXUIElementPerformAction(self.ref, "AXScrollToVisible")
        time.sleep(0.4)
        point = self.center()
        for kind in (kCGEventMouseMoved, kCGEventLeftMouseDown, kCGEventLeftMouseUp):
            event = CGEventCreateMouseEvent(None, kind, point, kCGMouseButtonLeft)
            CGEventSetIntegerValueField(event, kCGMouseEventClickState, 1)
            CGEventPost(kCGHIDEventTap, event)
            time.sleep(0.08)


def app(pid):
    return Element(AXUIElementCreateApplication(pid), pid)


def refreshed(running):
    """running (an NSRunningApplication) as it is now: what it reports is
    brought up to date only while this process's run loop runs."""
    from Foundation import NSDate, NSRunLoop
    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.05))
    return running


def snapshot(name):
    """A picture of the screen as a test failed, for the person reading the failure."""
    import subprocess
    import tempfile
    path = f"{tempfile.gettempdir()}/magpie-{name}-{int(time.time())}.png"
    subprocess.run(["screencapture", "-x", path], check=False)
    return path
