"""The notifications of the app on a Mac, with its own name and icon.

macOS only lets an app send them, and once you say yes. Until then, or if Briareo runs from its
code, send() says no and they go out another way.
"""

from __future__ import annotations

import functools
import uuid
from collections.abc import Callable

APP = "io.github.marcosr-se.briareo"
_kept: list = []  # macOS does not keep its delegates alive
_seen = {"yes": False, "no": False}  # what you have said, as far as is known


@functools.cache
def _center() -> object | None:
    import AppKit

    # Without an app around it, asking for the center would end the program.
    if AppKit.NSBundle.mainBundle().bundleIdentifier() != APP:
        return None
    import UserNotifications

    return UserNotifications.UNUserNotificationCenter.currentNotificationCenter()


@functools.cache
def _listener() -> type:
    import AppKit
    import objc
    import UserNotifications as system

    class BriareoNotices(AppKit.NSObject, protocols=[objc.protocolNamed("UNUserNotificationCenterDelegate")]):
        def userNotificationCenter_willPresentNotification_withCompletionHandler_(self, center, notice, answer):
            # Also with Briareo in front: it is only sent for an agent that you don't have in sight.
            answer(system.UNNotificationPresentationOptionBanner | system.UNNotificationPresentationOptionList)

        def userNotificationCenter_didReceiveNotificationResponse_withCompletionHandler_(self, center, response, done):
            try:
                self.clicked(str(response.notification().request().content().userInfo().get("agent") or ""))
            finally:
                done()

    return BriareoNotices


def listen(clicked: Callable[[str], None]) -> None:
    """Say what to do with the agent of a notification that you click. It has to be soon, in case one opened the app."""
    if (center := _center()) is None:
        return
    listener = _listener().alloc().init()
    listener.clicked = clicked
    _kept.append(listener)
    center.setDelegate_(listener)
    _look()


def _look() -> None:
    import UserNotifications as system

    def said(settings) -> None:
        status = settings.authorizationStatus()
        _seen.update(yes=status in (system.UNAuthorizationStatusAuthorized, system.UNAuthorizationStatusProvisional),
                     no=status == system.UNAuthorizationStatusDenied)

    _center().getNotificationSettingsWithCompletionHandler_(said)


def send(title: str, message: str, agent: str = "") -> bool:
    """Whether it is taken care of. If you said no to them, it is: nothing has to be shown."""
    if (center := _center()) is None:
        return False
    import UserNotifications as system

    _look()  # for the next one, because you can change your mind at any time
    if _seen["no"]:
        return True
    if not _seen["yes"]:
        # The system asks you only the first time.
        center.requestAuthorizationWithOptions_completionHandler_(system.UNAuthorizationOptionAlert, lambda yes, error: _look())
        return False
    content = system.UNMutableNotificationContent.alloc().init()
    content.setTitle_(title)
    content.setBody_(message)
    content.setUserInfo_({"agent": agent})
    center.addNotificationRequest_withCompletionHandler_(
        system.UNNotificationRequest.requestWithIdentifier_content_trigger_(uuid.uuid4().hex, content, None), None)
    return True
