"""Capturas de tela v2 — refeito do zero com BIBLIOTECA de verdade.

## Por que refeito

A v1 (ctypes puro: BitBlt/PrintWindow/GetDIBits escritos à mão) tinha três
falhas acumuladas: cursor desenhado à mão, DPI manual e um acessível do
diálogo que o MSAA do wx não entregava. A v2 usa BIBLIOTECAS provadas:

- **`mss`** (10.x): captura de tela/monitores multiplataforma, rápida,
  sem GDI manual, lida com DPI do Windows corretamente.
- **`PIL.ImageGrab`** (fallback + suporte a `all_screens`).
- **`PrintWindow` (ctypes, 15 linhas)** apenas para janela ativa — o
  ImageGrab não captura janela individual.

## Acessibilidade (o pilar do app)

O diálogo de captura é um **wx.Choice** (o controle que o NVDA lê neste app
— os combos de modo/alvo do painel de gravação falam) DENTRO de StaticBox
com título. E cada ação fala pelo `Speech` (accessible-output2):

- abrir o diálogo → fala "Captura de tela: <modo>"
- trocar o modo → fala o novo
- capturar → fala "Captura salva: <caminho completo>"
- Cancelar/Esc → fala "Captura cancelada"

O foco inicial vai no botão Capturar (botão NUNCA é mudo).

## Fluxo

Atalho global (Ctrl+Shift+PrintScreen) → diálogo com wx.Choice + "sempre
usar" + Capturar agora → captura pela biblioteca → salva em
Imagens\\Screenshots → fala o caminho. O modo salvo pré-seleciona o combo.
"""
from __future__ import annotations

import ctypes
import time
from pathlib import Path

import wx

from engine.logs import logger

_log = logger("ui.prints_v2")

_u32 = ctypes.WinDLL("user32", use_last_error=True)


# ═════════════════════════════════════════════ captura (bibliotecas)
def capturar_tela(mon: int = 0):
    """Tela inteira do monitor N.

    `mss` é o caminho rápido (DPI-correct), mas ele é um pacote EXTERNO:
    se o build congelado sair sem ele (foi o que aconteceu na 2.8.0 —
    `ModuleNotFoundError: No module named 'mss'` no log), a captura de
    tela inteira morria com "Falha na captura". O fallback `ImageGrab`
    do Pillow é nativo do pacote que já vai junto, então a função nunca
    fica sem implementação.
    """
    try:
        import mss
        import mss.tools
        with mss.mss() as sct:            # fecha o handle do Windows
            mons = sct.monitors           # [0] = virtual, [1..] = monitores
            idx = min(max(mon + 1, 1), len(mons) - 1)
            shot = sct.grab(mons[idx])
            from PIL import Image
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    except Exception as e:
        _log.warning("mss indisponível (%s) — caindo para ImageGrab", e)
        from PIL import ImageGrab
        # mon 0 = monitor principal; outro índice = área virtual inteira
        return ImageGrab.grab(all_screens=mon != 0)


def capturar_janela(hwnd: int):
    """Janela pelo hwnd — PrintWindow com PW_RENDERFULLCONTENT (GPU ok)."""
    from PIL import Image

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    r = RECT()
    _u32.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = max(1, r.right - r.left), max(1, r.bottom - r.top)

    hdc_win = _u32.GetWindowDC(hwnd)
    hdc_mem = ctypes.windll.gdi32.CreateCompatibleDC(hdc_win)
    bmp = ctypes.windll.gdi32.CreateCompatibleBitmap(hdc_win, w, h)
    old = ctypes.windll.gdi32.SelectObject(hdc_mem, bmp)
    PW_RENDERFULLCONTENT = 2
    _u32.PrintWindow(hwnd, hdc_mem, PW_RENDERFULLCONTENT)

    class BMIH(ctypes.Structure):
        _fields_ = [("biSize", ctypes.c_uint), ("biWidth", ctypes.c_long),
                    ("biHeight", ctypes.c_long), ("biPlanes", ctypes.c_ushort),
                    ("biBitCount", ctypes.c_ushort), ("biCompression", ctypes.c_uint),
                    ("biSizeImage", ctypes.c_uint), ("biXPels", ctypes.c_long),
                    ("biYPels", ctypes.c_long), ("biClrUsed", ctypes.c_uint),
                    ("biClrImportant", ctypes.c_uint)]

    bmi = BMIH(ctypes.sizeof(BMIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    ctypes.windll.gdi32.GetDIBits(hdc_mem, bmp, 0, h, buf,
                                  ctypes.byref(bmi), 0)
    ctypes.windll.gdi32.SelectObject(hdc_mem, old)
    ctypes.windll.gdi32.DeleteObject(bmp)
    ctypes.windll.gdi32.DeleteDC(hdc_mem)
    _u32.ReleaseDC(hwnd, hdc_win)
    img = Image.frombuffer("RGBA", (w, h), buf.raw, "raw", "BGRA", 0, 1)
    rr, gg, bb, aa = img.split()
    return Image.merge("RGBA", (bb, gg, rr, aa))


def pasta_padrao() -> Path:
    """Imagens do Windows\\Screenshots."""
    p = Path.home() / "Pictures" / "Screenshots"
    p.mkdir(parents=True, exist_ok=True)
    return p


def salvar(img, pasta: Path | None = None, formato: str = "png") -> Path:
    pasta = Path(pasta) if pasta else pasta_padrao()
    pasta.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H-%M-%S")
    ext = "jpg" if (formato or "png").lower().startswith("jp") else "png"
    caminho = pasta / f"Eternal Capture {stamp}.{ext}"
    i = 1
    while caminho.exists():
        caminho = pasta / f"Eternal Capture {stamp} ({i}).{ext}"
        i += 1
    img.save(caminho, "PNG" if ext == "png" else "JPEG", quality=92)
    _log.info("captura salva: %s (%dx%d)", caminho, img.width, img.height)
    return caminho


# ═════════════════════════════════════════════ diálogo (acessível)
class GerenciadorPrintsV2:
    """Atalhos globais → diálogo → captura (biblioteca) → fala → salvar."""

    def __init__(self, janela, falar) -> None:
        self.janela = janela
        self.falar = falar
        try:
            from ui import tones
            self._tons = {"inicio": tones.inicio, "salvo": tones.salvo,
                          "erro": tones.erro}
        except Exception:
            self._tons = {}
        self._hwnd_antes = 0

    def _t(self, chave: str, fallback: str = "") -> str:
        from ui.i18n import t
        try:
            v = t(f"print.{chave}")
            return v if v and v != f"print.{chave}" else fallback
        except Exception:
            return fallback

    def _tocar(self, nome: str) -> None:
        try:
            self._tons.get(nome, lambda: None)()
        except Exception as e:
            _log.error("tom %s: %s", nome, e)

    def _salvar_modo_padrao(self, modo: str) -> None:
        try:
            from engine.config import carregar, salvar as salvar_cfg
            cfg = carregar()
            cfg["print_modo"] = modo
            salvar_cfg(cfg)
            _log.info("modo padrão salvo: %s", modo)
        except Exception as e:
            _log.error("salvar modo: %s", e)

    def _modo_padrao(self) -> str:
        try:
            from engine.config import carregar
            return (carregar().get("print_modo") or "").strip()
        except Exception:
            return ""

    def acoes(self) -> dict:
        """SEM DIÁLOGO (pedido do usuário): cada atalho captura direto.
        printFull = tela inteira | printWindow = janela focada |
        printRegion = recorte (overlay)."""
        return {"printFull": self.capturar_tela,
                "printWindow": self.capturar_janela,
                "printRegion": self.capturar_recorte}



    def capturar_tela(self) -> None:
        import threading
        import time as _t

        def trabalho():
            try:
                _m0 = _t.time()
                self._tocar("inicio")
                _m1 = _t.time()
                _log.info("perf tela: tom=%.2fs", _m1 - _m0)
                img = capturar_tela(0)
                _m2 = _t.time()
                _log.info("perf tela: captura=%.2fs", _m2 - _m1)
                caminho = salvar(img)
                _m3 = _t.time()
                _log.info("perf tela: salvar=%.2fs", _m3 - _m2)
                self._tocar("salvo")
                self.falar(f"{self._t('screenshotSaved')}: {caminho}",
                           interrupt=True)
            except Exception:
                _log.error("captura tela", exc_info=True)
                self._tocar("erro")
                self.falar(self._t("screenshotFailed"), interrupt=True)

        threading.Thread(target=trabalho, daemon=True,
                         name="er-print-tela").start()

    def capturar_janela(self, hwnd: int = 0) -> None:
        """Janela FOCADA no momento do atalho (ou a hwnd passada pelo
        seletor). O app está na bandeja, o foreground é a janela do usuário."""
        import threading
        import time as _t

        def trabalho():
            try:
                _m0 = _t.time()
                self._tocar("inicio")
                _log.info("perf janela: tom=%.2fs", _t.time() - _m0)
                alvo = hwnd or _u32.GetForegroundWindow()
                if not alvo:
                    raise RuntimeError("nenhuma janela em primeiro plano")
                # SEMPRE a janela TOP-LEVEL (a inteira), nunca um child:
                raiz = _u32.GetAncestor(alvo, 2)  # GA_ROOT
                if raiz:
                    alvo = raiz
                titulo = self._titulo_janela(alvo)
                _log.info("janela alvo: '%s' (hwnd %s)", titulo, alvo)
                img = capturar_janela(alvo)
                caminho = salvar(img)
                self._tocar("salvo")
                self.falar(f"{self._t('screenshotSaved')}: {titulo}. "
                           f"{caminho}", interrupt=True)
            except Exception:
                _log.error("captura janela", exc_info=True)
                self._tocar("erro")
                self.falar(self._t("screenshotFailed"), interrupt=True)

        threading.Thread(target=trabalho, daemon=True,
                         name="er-print-janela").start()

    @staticmethod
    def _titulo_janela(hwnd: int) -> str:
        try:
            n = _u32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            _u32.GetWindowTextW(hwnd, buf, n + 1)
            return buf.value or "janela"
        except Exception:
            return "janela"

    def escolher_janela(self) -> None:
        """(futuro) Shift+atalho: lista janelas para escolher — em wx."""
        self.capturar_janela()

    def capturar_recorte(self) -> None:
        """Recorte: overlay fullscreen para arrastar um retângulo.
        Por enquanto anuncia o plano (overlay na próxima iteração)."""
        self.falar("Recorte: arraste com o mouse para selecionar a área. "
                   "Overlay em implementação — use tela inteira ou janela "
                   "por enquanto.", interrupt=True)
        _log.info("recorte: overlay ainda não implementado")
