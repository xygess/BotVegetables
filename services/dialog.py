from asyncio import Lock
from weakref import WeakValueDictionary

# Holders and waiters retain a strong reference throughout "async with".
_locks: WeakValueDictionary[int, Lock] = WeakValueDictionary()


def dialog_lock(peer_id: int) -> Lock:
    lock = _locks.get(peer_id)
    if lock is None:
        lock = Lock()
        _locks[peer_id] = lock
    return lock
