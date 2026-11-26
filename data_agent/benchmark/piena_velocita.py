"""Il processo del benchmark sempre a piena velocità della CPU (solo Windows).

Su Windows 11, con un processore ibrido (core P veloci e core E lenti), un processo che lavora a lungo
senza una finestra in primo piano può finire in "EcoQoS": Windows lo sposta sui core E e lo rallenta.
Misurato su questo PC: con il dataset 100× caricato il briefing a 1× passava da 0,10 a 0,38 s, e
restava lento anche dopo aver liberato la memoria. Le misure dipenderebbero dall'ordine e dalla durata
delle prove invece che dal codice. disattiva_ecoqos() chiede a Windows di non limitare questo processo
(SetProcessInformation con ProcessPowerThrottling); su altri sistemi non fa niente.
"""

import ctypes
import sys

_PROCESS_POWER_THROTTLING = 4         # ProcessPowerThrottling, PROCESS_INFORMATION_CLASS
_EXECUTION_SPEED = 0x1                # PROCESS_POWER_THROTTLING_EXECUTION_SPEED
_IGNORE_TIMER_RESOLUTION = 0x4        # PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION


class _Stato(ctypes.Structure):
    _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]


def disattiva_ecoqos() -> bool:
    """True se Windows ha accettato (StateMask 0 = mai limitato); False altrove o se non riesce."""
    if sys.platform != "win32":
        return False
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    stato = _Stato(1, _EXECUTION_SPEED | _IGNORE_TIMER_RESOLUTION, 0)
    return bool(kernel32.SetProcessInformation(ctypes.c_void_p(kernel32.GetCurrentProcess()), _PROCESS_POWER_THROTTLING,
                                               ctypes.byref(stato), ctypes.sizeof(stato)))
