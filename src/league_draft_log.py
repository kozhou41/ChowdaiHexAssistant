"""Read the active client's own draft events if gameflow is unavailable.

Only the phase, queue evidence and anonymous draft fields survive a read.
Never mirror the log, use a previous process, or infer a local player.
"""
import json
import os
from pathlib import Path
import re
import time


def _client_path(pid, *, with_start=False):
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32')
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                   ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        buf = ctypes.create_unicode_buffer(32768)
        n = wintypes.DWORD(len(buf))
        if not kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(n)):
            return None
        if not with_start:
            return Path(buf.value)
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        times = [wintypes.FILETIME() for _ in range(4)]
        if kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
            return Path(buf.value), (created - 116444736000000000) * 100
    finally:
        kernel.CloseHandle(handle)


def locate(pid, ux):
    roots = []
    for process in (pid, ux):
        exe = _client_path(process)
        if exe and exe.name.lower() in ('leagueclient.exe', 'leagueclientux.exe'):
            roots += [exe.parent, exe.parent/'Game', exe.parent.parent/'Game']
    if os.environ.get('LOL_GAME_CFG'):
        roots.append(Path(os.environ['LOL_GAME_CFG']).parent.parent)
    if not roots:
        from game_cfg import CANDIDATES
        roots.extend(Path(cfg).parent.parent for cfg in CANDIDATES)
    newest, modified = None, 0
    for root in dict.fromkeys(roots):
        try:
            for file in (root/'Logs'/'LeagueClient Logs').glob(f'*_{pid}_LeagueClient.log'):
                stamp = file.stat().st_mtime
                if stamp > modified:
                    newest, modified = file, stamp
        except OSError:
            continue
    return newest


_PHASE = re.compile(rb"rcp-be-lol-gameflow\| GameflowStateMachine LogStateEntry:\w+ 'Gameflow::([^']+)'")
_QUEUE = b'rcp-be-lol-gameflow| UpdateQueueData: '
_CREATE = b'rcp-be-lol-champ-select| Creating champ select session.'
_SESSION = b'rcp-be-lol-champ-select| /lol-champ-select/v1/session: '
_DELETE = b'rcp-be-lol-champ-select| Deleting champ select session.'
_TAIL = 512 * 1024
_PREVIEW_SECONDS = 6.
# Observed top-level session.queueId for matchmade and custom KIWI.
# Neither mapId nor the nested gameTypeConfig.id identifies this mode.
KIWI_QUEUE_IDS = frozenset((2400, 3270))
ARAM_QUEUE_ID = 450
_PREDECESSORS = {
    'Matchmaking': ('Lobby', 'ReadyCheck'),  # a failed ready check can requeue
    'ReadyCheck': ('Lobby', 'Matchmaking'),
    'ChampSelect': ('Lobby', 'Matchmaking', 'ReadyCheck'),
}


def ordinary_aram(record):
    # Only queue identifiers count. Never treat a session, map or game type ID as a queue.
    queue = record.get('queue')
    return (record.get('queueId') == ARAM_QUEUE_ID or isinstance(queue, dict)
            and (queue.get('id') == ARAM_QUEUE_ID or queue.get('queueId') == ARAM_QUEUE_ID))


def _excluded(record):
    # Only explicit facts about the active session. The client also advertises
    # spectatorEnabled and isBotHonoringAllowed in normal KIWI matchmaking.
    return (ordinary_aram(record) or record.get('gameMode') not in (None, 'KIWI') or
            any(record.get(k) for k in ('isSpectating', 'isSpectator', 'isCoopVsAI', 'isTutorial')))


def custom_game_flag(record):
    """Missing is unknown. Conflicting or malformed flags cannot authorize a draft."""
    value = record.get('isCustomGame')
    alternate = record.get('isCustom')
    if value is None:
        value = alternate
    if value is not None and (type(value) is not bool or
                              (alternate is not None and alternate is not value)):
        raise ValueError('invalid custom game evidence')
    return value


class DraftLog:
    def __init__(self, parse):
        self.parse = parse
        self.reset()

    def reset(self):
        self.path = self.owner = None
        self.phase_event = None
        self.offset = self.next_search = 0
        self._clear_phase()

    def _clear_phase(self):
        self.phase = self.draft = None
        self.selection_at = self.session_at = None
        self.kiwi_queue = self.creating = False
        self.awaiting_create_until = None
        self._clear_mode()

    def _clear_mode(self):
        self._queue_id = self._custom = None
        self._session_id = self._session_custom = None
        self._queue_kiwi = self._session_kiwi = self._denied = False

    @property
    def kiwi_rejected(self):
        return self.phase == 'ChampSelect' and self._denied

    @property
    def kiwi_confirmed(self):
        return (self.phase == 'ChampSelect' and not self._denied
                and (self._queue_kiwi or self._session_kiwi))

    def _check_selection(self, qid, custom):
        # Once selection starts, retain constraints across partial updates.
        # These fields can veto a mismatch but never confirm a later pick.
        if self._session_id is None:
            self._session_id = self._queue_id
        if self._session_custom is None:
            self._session_custom = self._custom
        if qid is not None:
            if type(qid) is not int or self._session_id not in (None, qid):
                self._denied = True
                return
            self._session_id = qid
        if custom is not None:
            if self._session_custom is not None and custom is not self._session_custom:
                self._denied = True
            self._session_custom = custom
        if (self._session_id in KIWI_QUEUE_IDS and self._session_custom is not None
                and self._session_custom is not (self._session_id == 3270)):
            self._denied = True

    def _queue_update(self, queue):
        qid = queue.get('id')
        try:
            custom = custom_game_flag(queue)
        except ValueError:
            self._denied = True
            custom = None
        # Changing queues in the same lobby does not necessarily re-enter Lobby.
        # Never clear a conflict on a re-announcement of the same queue, a
        # partial event, or a change during ready check / champion selection.
        if (self.phase in ('Lobby', 'Matchmaking') and self._queue_id is not None
                and self._queue_id > 0 and type(qid) is int and qid != self._queue_id
                and qid in KIWI_QUEUE_IDS and queue.get('gameMode') == 'KIWI'
                and custom is (qid == 3270) and not _excluded(queue)):
            self._clear_mode()
        if self.phase == 'ChampSelect':
            self._check_selection(qid, custom)
        if (qid == ARAM_QUEUE_ID or _excluded(queue)
                or (qid is not None and type(qid) is not int)
                or (qid in KIWI_QUEUE_IDS and custom is not None and custom is not (qid == 3270))):
            self._denied = True
        self._queue_kiwi = queue.get('gameMode') == 'KIWI'
        self._queue_id = qid if type(qid) is int else None
        self._custom = custom if type(custom) is bool else None

    def _check_session_mode(self, session):
        qid = session.get('queueId')
        try:
            custom = custom_game_flag(session)
        except ValueError:
            self._denied = True
            return False
        known = type(qid) is int and qid in KIWI_QUEUE_IDS
        # Do not inherit a different lobby's mode. A new queue number can still
        # work when a matching queue event explicitly identifies it as KIWI.
        self._check_selection(qid, custom)
        if _excluded(session) or (qid is not None and not known and qid != self._queue_id):
            self._denied = True
        return known

    def _preview(self, until):
        self.draft = dict(initialSelectionPending=True, readInitialTitles=True,
                          initialPreview=True, initialPreviewUntil=until)
        self.awaiting_create_until = None

    def _consume(self, line, live_at=None):
        # Only accept the native module/severity prefix, never quoted text
        # embedded in a message, chat, or another log component.
        prefix = line.split(b'|', 2)
        if (len(prefix) != 3 or prefix[1].strip() not in (b'ALWAYS', b'OKAY')
                or not prefix[0].replace(b'.', b'', 1).isdigit()):
            return
        body = prefix[2].lstrip()
        match = _PHASE.match(body)
        if match:
            previous = self.phase
            self.phase = match[1].split(b'::')[-1].decode('ascii', 'ignore')
            self.phase_event = self.phase if live_at is not None else None
            if previous not in _PREDECESSORS.get(self.phase, ()):
                self._clear_mode()
            self.draft = None
            self.session_at = None
            self.selection_at = live_at if self.phase == 'ChampSelect' else None
            # Start looking for visible cards only in the same live KIWI queue.
            # Create and ChampSelect can arrive in either order. No assigned
            # champion or team is inferred before the actual session.
            self.awaiting_create_until = None
            if (self.phase == 'ChampSelect' and previous == 'ReadyCheck'
                    and self.kiwi_queue and live_at is not None):
                self.awaiting_create_until = live_at + _PREVIEW_SECONDS
                if self.creating:
                    self._preview(self.awaiting_create_until)
            self.creating = False
            if not (live_at is not None and (previous, self.phase) in (
                    ('Matchmaking', 'ReadyCheck'), ('ReadyCheck', 'Matchmaking'))):
                self.kiwi_queue = False
        elif body.startswith(_QUEUE):
            self.phase_event = None
            can_confirm = self.phase == 'Matchmaking' or (self.phase == 'ReadyCheck' and self.kiwi_queue)
            self.kiwi_queue = self.creating = False
            self.awaiting_create_until = None
            if self.draft and self.draft.get('initialPreview'):
                self.draft = None
            if self.phase in ('Lobby', 'Matchmaking', 'ReadyCheck', 'ChampSelect'):
                try:
                    queue = json.loads(body[len(_QUEUE):])
                except (ValueError, RecursionError):
                    queue = None
                self._queue_update(queue if isinstance(queue, dict) else {})
                self.kiwi_queue = (can_confirm and live_at is not None and self._queue_kiwi
                                   and not self._denied and self._custom is False)
        elif body == _CREATE:
            self.phase_event = None
            self.creating = self.phase == 'ReadyCheck' and self.kiwi_queue and live_at is not None
            if (self.phase == 'ChampSelect' and self.awaiting_create_until is not None
                    and live_at is not None and live_at < self.awaiting_create_until):
                self._preview(self.awaiting_create_until)
        elif body.startswith(_DELETE):
            self.phase_event = None
            self._clear_mode()
            if self.phase == 'ChampSelect':
                self.phase = None
            self.draft = None
            self.selection_at = self.session_at = None
            self.kiwi_queue = self.creating = False
            self.awaiting_create_until = None
        elif self.phase == 'ChampSelect' and body.startswith(_SESSION):
            self.phase_event = None
            self.draft = None
            self.session_at = None
            self._session_kiwi = False
            self.awaiting_create_until = None
            try:
                session = json.loads(body[len(_SESSION):])
                known_kiwi = self._check_session_mode(session)
                if (session.get('isSpectating') or not session.get('allowSubsetChampionPicks')
                        or not session.get('benchEnabled') or not 1 <= len(session['myTeam']) <= 5):
                    return
                data = self.parse(session)
                cells = [m['cellId'] for m in data['team']]
                if (not all(type(v) is int and v >= 0 for v in cells) or len(set(cells)) != len(cells)
                        or sum(m['isSelf'] for m in data['team']) != 1):
                    return
                if data.get('initialSelectionPending'):
                    data['readInitialTitles'] = True
                self._session_kiwi = known_kiwi
                self.draft = data
                self.session_at = live_at
            except (ValueError, AttributeError, TypeError, KeyError, RecursionError, OverflowError):
                pass

    def read(self, path, now):
        self.phase_event = None
        info = path.stat()
        if not -2 <= now - info.st_mtime <= 90:
            self.offset = 0
            self._clear_phase()
            return
        if self.draft and self.draft.get('initialPreview') and now >= self.draft['initialPreviewUntil']:
            self.draft = None
        if info.st_size == self.offset:
            return
        # Never replay an early preview from a startup tail or a replaced log.
        live_at = now if self.offset and abs(now - info.st_mtime) <= 2 else None
        if info.st_size < self.offset or info.st_size-self.offset > _TAIL:
            self._clear_phase()
            live_at = None
            self.offset = max(0, info.st_size-_TAIL)
        with path.open('rb') as file:
            file.seek(self.offset)
            block = file.read(_TAIL)
        # A log append may end halfway through a UTF-8 character or JSON value.
        complete = block.rfind(b'\n')+1
        for line in block[:complete].splitlines():
            self._consume(line, live_at)
        self.offset += complete
        if self.offset != info.st_size or abs(now - info.st_mtime) > .4:
            self.phase_event = None

    def poll(self, clients, ux, now=None):
        now = time.time() if now is None else now
        if not clients or len(clients) != 1 or not ux or len(ux) != 1:
            self.reset()
            return
        owner = clients[0], ux[0]
        if self.owner != owner:
            self.reset()
            self.owner = owner
        try:
            if self.path is None and now >= self.next_search:
                self.next_search = now + 3
                self.path = locate(*owner)
            if self.path:
                self.read(self.path, now)
        except (OSError, ValueError, AttributeError):
            self.reset()
            # Keep only the PID pair. Otherwise the next poll sees a new
            # owner, clears the delay and repeats the failed directory scan.
            self.owner = owner
            self.next_search = now + 3
