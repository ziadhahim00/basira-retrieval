"""Windows-only subset for the frozen builder: peak working set in KiB."""
from types import SimpleNamespace
import psutil
RUSAGE_SELF=0
def getrusage(who):
    if who != RUSAGE_SELF:
        raise ValueError(who)
    return SimpleNamespace(ru_maxrss=psutil.Process().memory_info().peak_wset / 1024)
