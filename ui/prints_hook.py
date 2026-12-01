"""Hook global de teclado para a tecla PrintScreen (sobrepor o Windows).

## Por que NÃO RegisterHotKey para a PrintScreen

O `RegisterHotKey` do nosso app registra `Ctrl+Shift+PrintScreen` com sucesso
(o log diz OK e o WM_HOTKEY chega), MAS o Windows 10 22H2 processa a
PrintScreen ANTES, com um hook de baixo nível próprio (a opção "usar o botão
Print Screen para abrir a captura de tela" é o padrão em builds recentes).
Resultado: o SNIPPING TOOL abre JUNTO — o usuário vê os dois disparando.

O único mecanismo que ganha do sistema é o MESMO que ele usa: um hook de
baixo nível (`WH_KEYBOARD_LL`). Um hook LL roda ANTES da fila de hotkeys e
pode ENGOLIR a tecla (devolver 1 sem propagar) — aí o Windows nunca vê.

## Regras do hook (quem captura o quê)

| Tecla | Ação do Eternal | Windows vê? |
|---|---|---|
| PrintScreen sozinha | tela inteira | **não** (engolida) |
| PrintScreen + Alt | janela ativa | não |
| PrintScreen + Shift | recorte (overlay) | não |
| PrintScreen + Ctrl | passa (não é nosso) | sim |

MOD_NOREPEAT não existe em hook LL: filtramos o auto-repeat pelo lParam
(LLKHF_REPEAT) — segurar a tecla dispara UMA vez.

## threading

`SetWindowsHookExW(WH_KEYBOARD_LL, ...)` exige bomba de mensagens na thread
que instalou (a callback roda nela). Criamos uma thread dedicada com
GetMessage loop — nunca travamos o wx. A captura em si é despachada para o
wx via `wx.CallAfter` (o overlay precisa da main thread).
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

from engine.logs import logger

_log = logger("ui.prints_hook")

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
LLKHF_ALTDOWN = 0x20
LLKHF_REPEAT = 0x40

VK_SNAPSHOT = 0x2C          # PrintScreen
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_MENU = 0x12


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD),
                ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_void_p)]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int,
                              ctypes.c_ssize_t, ctypes.POINTER(KBDLLHOOKSTRUCT))


class HookPrintScreen:
    """Instala o hook LL numa thread própria; engole PrintScreen conforme
    os modificadores e chama as ações do Eternal."""

    def __init__(self, ao_tela, ao_janela, ao_recorte) -> None:
        self.ao_tela = ao_tela            # callables (rodarão na main thread)
        self.ao_janela = ao_janela
        self.ao_recorte = ao_recorte
        self._hhook = None
        self._thread = None
        self._thread_id = None
        self._ativo = False
        self._u32 = ctypes.WinDLL("user32", use_last_error=True)
        self._u32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC,
                                                wintypes.HINSTANCE, wintypes.DWORD]
        self._u32.SetWindowsHookExW.restype = wintypes.HHOOK
        self._u32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG),
                                          wintypes.HWND, wintypes.UINT, wintypes.UINT]
        self._proc = HOOKPROC(self._callback)

    # ------------------------------------------------------------ estado
    @property
    def ativo(self) -> bool:
        return self._ativo

    # ------------------------------------------------------------ ciclo
    def instalar(self) -> bool:
        if self._ativo:
            return True
        import queue
        self._fila = queue.Queue()
        threading.Thread(target=self._worker, daemon=True,
                         name="er-printscreen-worker").start()
        self._thread = threading.Thread(target=self._bombeia, daemon=True,
                                        name="er-printscreen-hook")
        self._thread.start()
        # esperar a thread instalar o hook
        for _ in range(40):
            if self._ativo:
                return True
            time.sleep(0.05)
        return self._ativo

    def desinstalar(self) -> None:
        if not self._ativo:
            return
        if self._thread_id:
            # PostThreadMessage WM_QUIT para o loop
            self._u32.PostThreadMessageW.argtypes = [wintypes.DWORD,
                                                     wintypes.UINT,
                                                     wintypes.WPARAM,
                                                     wintypes.LPARAM]
            self._u32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT
        self._ativo = False

    def _worker(self) -> None:
        """Consome a fila do hook e dispatcha para o wx. NUNCA roda no caminho
        do input do sistema — o hook LL só enfileira e solta."""
        import queue
        while self._ativo:
            try:
                acao = self._fila.get(timeout=0.5)
            except Exception:
                continue
            try:
                import wx
                wx.CallAfter({
                    "tela": self.ao_tela,
                    "janela": self.ao_janela,
                    "recorte": self.ao_recorte,
                }.get(acao, self.ao_tela))
            except Exception as e:
                _log.error("worker print falhou: %s: %s", type(e).__name__, e)

    def _bombeia(self) -> None:
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        self._hhook = self._u32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self._proc, None, 0)
        if not self._hhook:
            _log.error("WH_KEYBOARD_LL não instalou (erro %s)",
                       ctypes.get_last_error())
            return
        self._ativo = True
        _log.info("hook PrintScreen LL instalado (PrintScreen é do Eternal; "
                  "Windows não abre o Snipping Tool)")
        msg = wintypes.MSG()
        while self._u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        self._u32.UnhookWindowsHookEx(self._hhook)
        self._ativo = False
        _log.info("hook PrintScreen LL removido")

    # ------------------------------------------------------------ callback
    def _callback(self, code: int, wparam: int, lparam):
        """REGRA DE OURO do hook LL: a callback roda no caminho do input do
        SISTEMA INTEIRO — se ela demorar (timeout do Windows: LowLevelHooksTimeout,
        300 ms padrão), o input congela PARA TODO O PC (o travamento relatado).
        Aqui NADA lento: só leitura de estado + agendamento. A captura roda
        numa thread worker própria, NUNCA aqui nem via wx.CallAfter direto
        (deadlock com main thread ocupada no boot = mesmo travamento)."""
        try:
            if code >= 0 and wparam in (WM_KEYDOWN, WM_SYSKEYDOWN,
                                        WM_KEYUP, 0x0105):
                kb = lparam.contents
                if kb.vkCode == VK_SNAPSHOT:
                    # KEYUP engolido também: o Snipping Tool dispara no KEYUP
                    if wparam in (WM_KEYUP, 0x0105):
                        return 1
                    if kb.flags & LLKHF_REPEAT:
                        return 1
                    ctrl = _tecla_segura(VK_CONTROL)
                    shift = _tecla_segura(VK_SHIFT)
                    alt = bool(kb.flags & LLKHF_ALTDOWN) or _tecla_segura(VK_MENU)
                    if not ctrl:
                        # fila + worker: zero trabalho na callback
                        self._fila.put(("janela" if alt else
                                        "recorte" if shift else "tela"))
                        # ENGOLIR: o Windows (Snipping Tool) nunca vê a tecla
                        return 1
        except Exception as e:
            _log.error("hook print callback erro: %s: %s", type(e).__name__, e)
        return _u32.CallNextHookEx(None, code, wparam, lparam)


def _tecla_segura(vk: int) -> bool:
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:
        return False

