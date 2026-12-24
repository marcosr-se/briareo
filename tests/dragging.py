"""A drag of files over a web view, as macOS would tell it. With its own pasteboard, never yours."""

import AppKit
import objc
from Foundation import NSURL, NSMakePoint, NSObject


class FakeDrag(NSObject):
    def draggingPasteboard(self):
        return self.board

    def draggingSource(self):
        return None

    def draggingLocation(self):
        return NSMakePoint(*self.at)

    def draggingSourceOperationMask(self):
        return AppKit.NSDragOperationEvery

    def draggingDestinationWindow(self):
        return self.window

    def draggingSequenceNumber(self):
        return 1

    def numberOfValidItemsForDrop(self):
        return 1

    def setNumberOfValidItemsForDrop_(self, number):
        pass

    def draggingFormation(self):
        return 0

    def setDraggingFormation_(self, formation):
        pass

    def animatesToDestination(self):
        return False

    def setAnimatesToDestination_(self, animates):
        pass

    @objc.typedSelector(b"v@:Q@@@@?")
    def enumerateDraggingItemsWithOptions_forView_classes_searchOptions_usingBlock_(self, *args):
        pass


def drop(view, paths, at, wait):
    """Drop files on a point of the view, from its lower left corner. Whether the page wanted them."""
    drag = FakeDrag.alloc().init()
    drag.board, drag.at, drag.window = AppKit.NSPasteboard.pasteboardWithUniqueName(), at, view.window()
    try:
        drag.board.clearContents()
        drag.board.writeObjects_([NSURL.fileURLWithPath_(str(path)) for path in paths])
        view.draggingEntered_(drag)
        wait()
        view.draggingUpdated_(drag)
        wait()
        if not view.draggingUpdated_(drag):
            view.draggingExited_(drag)
            return False
        view.prepareForDragOperation_(drag)
        view.performDragOperation_(drag)
        wait()
        return True
    finally:
        drag.board.releaseGlobally()
