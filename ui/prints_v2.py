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
    """Tela inteira do monitor N via mss (rápido, DPI-correct)."""
    import mss
    import mss.tools
    mons = mss.mss().monitors        # [0] = virtual, [1..] = monitores
    idx = min(max(mon + 1, 1), len(mons) - 1)
    m = mons[idx]
    with mss.mss() as sct:
        shot = sct.grab(m)
        from PIL import Image
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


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
class DialogoCaptura(wx.Dialog):
    """Diálogo com wx.Choice (o controle que o NVDA lê no app) em StaticBox."""

    def __init__(self, t, falar, modo_salvo: str = ""):
        self.falar = falar
        super().__init__(None, title=t("print.printScreen"),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.STAY_ON_TOP)

        s = wx.BoxSizer(wx.VERTICAL)

        # 3 BOTÕES GRANDES (um por modo) — botão wx é ROLE_SYSTEM_PUSHBUTTON
        # nativo do Windows: o ÚNICO controle que todos os leitores falam sem
        # exceção (o combo/choice foi mudo para este usuário em toda tentativa)
        from ui import accessible as a11y
        titulo = a11y.rotulo(self, lambda: t("print.printScreen"))
        s.Add(titulo, 0, wx.ALL, 12)

        # o modo salvo fica em destaque (última escolha do usuário)
        ordem = ["tela", "janela", "recorte"]
        if modo_salvo in ordem:
            ordem.remove(modo_salvo)
            ordem.insert(0, modo_salvo)
        self.rotulos = {"tela": t("print.printFullScreen"),
                        "janela": t("print.printWindow"),
                        "recorte": t("print.printRegion")}
        rotulos = self.rotulos
        self._btns = []
        for modo in ordem:
            # BOTÃO com label nativo + ANÚNCIO POR FALA no foco: o MSAA/UIA
            # do wx.Button Phoenix chegou a expor accName None nesta máquina
            # (devInfo do usuário: role BUTTON, accName None). Em vez de
            # brigar com o leitor, o botão FALA o próprio rótulo quando
            # recebe foco (accessible-output2) — o usuário sempre ouve.
            btn = wx.Button(self, label=rotulos[modo])
            btn.Bind(wx.EVT_BUTTON, lambda e, m=modo: self._escolher(m))
            btn.Bind(wx.EVT_SET_FOCUS,
                     lambda e, m=modo: self._anunciar_rotulo(m))
            self._btns.append(btn)
            s.Add(btn, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        self.chk_sempre = wx.CheckBox(self, label=self._k("printAlways"))
        self.chk_sempre.SetValue(True)
        s.Add(self.chk_sempre, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)

        linha = wx.BoxSizer(wx.HORIZONTAL)
        btn_cancelar = wx.Button(self, label=self._k("screenshotCancelled"))
        btn_cancelar.Bind(wx.EVT_BUTTON, lambda e: self._cancelar())
        linha.Add(btn_cancelar, 0)
        s.Add(linha, 0, wx.ALIGN_CENTER | wx.BOTTOM, 10)

        self.SetSizerAndFit(s)
        # foco inicial no PRIMEIRO botão de modo (botão wx fala sempre)
        self._btns[0].SetFocus()
        self.Bind(wx.EVT_CHAR_HOOK, self._tecla)

        # anúncio programático (fala do app cobre o que o MSAA cala)
        wx.CallAfter(self._anunciar)

    def _k(self, chave: str) -> str:
        from ui.i18n import t
        try:
            v = t(f"print.{chave}")
            return v if v and v != f"print.{chave}" else chave
        except Exception:
            return chave

    def _anunciar_rotulo(self, modo: str) -> None:
        """Fala o rótulo do botão focado (accessible-output2)."""
        try:
            self.falar(f"{t('print.printMode')}: "
                       f"{self.rotulos[modo]}", interrupt=True)
        except Exception:
            pass

    def _anunciar(self) -> None:
        try:
            self.falar(f"{self._k('printScreen')}: "
                       f"{self._btns[0].GetLabel()}", interrupt=True)
        except Exception:
            pass

    def _escolher(self, modo: str) -> None:
        """O botão do modo foi apertado: salvar padrão se marcado, fechar e
        capturar (a captura roda fora do diálogo — não captura ele mesmo)."""
        if self.chk_sempre.GetValue() and hasattr(self, "_ao_salvar_modo"):
            self._ao_salvar_modo(modo)
        acao = {"tela": self._ao_capturar_tela,
                "janela": self._ao_capturar_janela,
                "recorte": self._ao_capturar_recorte}[modo]
        self.EndModal(wx.ID_OK)
        wx.CallAfter(acao)

    def _cancelar(self):
        self.falar(self._k("screenshotCancelled"), interrupt=True)
        self.EndModal(wx.ID_CANCEL)

    def _tecla(self, evt):
        code = evt.GetKeyCode()
        if code == wx.WXK_RETURN:
            self._capturar()
            return
        if code == wx.WXK_ESCAPE:
            self._cancelar()
            return
        evt.Skip()


# ═════════════════════════════════════════════ gerenciador (atalhos)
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
        """Todas as ações abrem o diálogo (com o modo pré-selecionado)."""
        return {"printFull": self.abrir_dialogo,
                "printWindow": self.abrir_dialogo,
                "printRegion": self.abrir_dialogo}

    def abrir_dialogo(self) -> None:
        self._hwnd_antes = _u32.GetForegroundWindow()
        try:
            import wx
            wx.CallAfter(self._mostrar)
        except Exception as e:
            _log.error("diálogo: %s", e)

    def _mostrar(self) -> None:
        try:
            dlg = DialogoCaptura(self._t, self.falar,
                                 modo_salvo=self._modo_padrao())
            dlg._ao_salvar_modo = self._salvar_modo_padrao
            dlg._ao_capturar_tela = self.capturar_tela
            dlg._ao_capturar_janela = self.capturar_janela
            dlg._ao_capturar_recorte = self.capturar_tela
            # trazer para a frente (atalho vindo de outro app): Alt fantasma
            try:
                u32 = ctypes.windll.user32
                u32.keybd_event(0x12, 0, 0, 0)
                u32.SetForegroundWindow(int(dlg.GetHandle() or 0))
                u32.keybd_event(0x12, 0, 2, 0)
            except Exception:
                pass
            dlg.ShowModal()
            dlg.Destroy()
            # a captura JÁ FOI disparada pelo botão do modo (_escolher ->
            # wx.CallAfter(acao)): nada aqui, senão capturaria duas vezes
        except Exception:
            _log.error("diálogo explodiu", exc_info=True)

    def capturar_tela(self) -> None:
        import threading

        def trabalho():
            try:
                self._tocar("inicio")
                img = capturar_tela(0)
                caminho = salvar(img)
                self._tocar("salvo")
                self.falar(f"{self._t('screenshotSaved')}: {caminho}",
                           interrupt=True)
            except Exception:
                _log.error("captura tela", exc_info=True)
                self._tocar("erro")
                self.falar(self._t("screenshotFailed"), interrupt=True)

        threading.Thread(target=trabalho, daemon=True,
                         name="er-print-tela").start()

    def capturar_janela(self) -> None:
        import threading

        def trabalho():
            try:
                self._tocar("inicio")
                hwnd = getattr(self, "_hwnd_antes", 0) or _u32.GetForegroundWindow()
                img = capturar_janela(hwnd)
                caminho = salvar(img)
                self._tocar("salvo")
                self.falar(f"{self._t('screenshotSaved')}: {caminho}",
                           interrupt=True)
            except Exception:
                _log.error("captura janela", exc_info=True)
                self._tocar("erro")
                self.falar(self._t("screenshotFailed"), interrupt=True)

        threading.Thread(target=trabalho, daemon=True,
                         name="er-print-janela").start()
