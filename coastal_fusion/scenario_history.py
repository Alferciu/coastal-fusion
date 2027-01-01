"""Bounded Qt undo commands for prepared scenario data, never runtime state."""
from contextlib import contextmanager
from PySide6 import QtGui


class _ScenarioChange(QtGui.QUndoCommand):
    def __init__(self, editor, before, after, text):
        super().__init__(text)
        self.editor = editor
        self.before = before
        self.after = after
        self._already_applied = True

    def undo(self):
        self.editor._restore_history_state(self.before)

    def redo(self):
        # QUndoStack.push calls redo, but the ordinary editor operation has
        # already applied this first state. Later redo restores its exact IDs.
        if self._already_applied:
            self._already_applied = False
        else:
            self.editor._restore_history_state(self.after)


class ScenarioHistory:
    def __init__(self, editor):
        self.editor = editor
        self.stack = QtGui.QUndoStack(editor)
        self.stack.setUndoLimit(100)
        self.depth = 0
        self.restoring = False

    @contextmanager
    def transaction(self, text):
        if self.restoring or self.editor._loading:
            yield
            return
        outer = self.depth == 0
        before = self.editor._history_state() if outer else None
        self.depth += 1
        try:
            yield
        except BaseException:
            raise
        else:
            if outer:
                after = self.editor._history_state()
                # Selection and staged tools are not scenario edits. In
                # particular, cancelling a route must not create a command.
                if before['configuration'] != after['configuration']:
                    self.stack.push(_ScenarioChange(self.editor, before, after, text))
        finally:
            self.depth -= 1

    def navigate(self, redo=False):
        owner = self.editor
        if not owner._editing_enabled or not owner.isEnabled():
            return False
        available = self.stack.canRedo() if redo else self.stack.canUndo()
        if not available:
            return False
        owner.history_navigation_requested.emit()
        owner.cancel_drawing()
        if redo:
            self.stack.redo()
        else:
            self.stack.undo()
        return True

    def reset(self):
        self.stack.clear()
        self.stack.setClean()

    @contextmanager
    def restoring_state(self):
        previous = self.restoring
        self.restoring = True
        try:
            yield
        finally:
            self.restoring = previous
