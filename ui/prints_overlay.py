"""Overlay de recorte estilo Win+Shift+S: tela escurece, arrasta, solta.

## Acessibilidade (o app é para cegos)

Dois modos, escolhidos automaticamente:

1. **VISUAL** (mouse): janela fullscreen translúcida com "lupa" ampliada na
   borda (igual à Ferramenta de Captura do Windows). Arrastar solta o retângulo.
2. **POR TECLADO / LEITOR DE TELA** (padrão do Eternal): sem arrastar. O
   overlay instrui por fala, e a seleção é feita por SETAS + ENTER:
     - Enter fixa o primeiro canto (a posição atual do cursor)
     - setas movem o canto em passos de 16 px (com Shift: 1 px; com Ctrl: 64 px)
     - Enter de novo fixa o segundo canto e captura
     - Esc cancela com fala
   O leitor de tela ouve cada passo (posição falada a cada movimento, com
   throttle de 300 ms — tempestade de eventos afoga a fala).

## Fala e sons

Usa o `speech` e `tones` da UI (os mesmos da gravação) — nenhum som novo: o
tom de início/salvo é o mesmo conjunto, para consistência sonora.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

import wx

from engine.logs import logger
from engine.prints import capturar_recorte

_log = logger("ui.prints_overlay")

# passos do teclado
PASSO_FINO, PASSO_NORMAL, PASSO_GROSSO = 1, 16, 64


class OverlayRecorte(wx.Frame):
    """Janela fullscreen com máscara; seleção por mouse OU teclado."""

    def __init__(self, ao_concluir, ao_cancelar, falar, tom):
        # geometry do virtual screen (todos os monitores)
        u32 = ctypes.windll.user32
        x = u32.GetSystemMetrics(76)
        y = u32.GetSystemMetrics(77)
        w = u32.GetSystemMetrics(78)
        h = u32.GetSystemMetrics(79)

        super().__init__(None, size=(w, h), pos=(x, y),
                         style=wx.FRAME_NO_TASKBAR | wx.STAY_ON_TOP)
        self.SetTransparent(110)
        self.ao_concluir = ao_concluir
        self.ao_cancelar = ao_cancelar
        self.falar = falar
        self.tom = tom

        self.inicio = None            # (x, y) do primeiro canto
        self.atual = None             # posição corrente do canto móvel
        self._ultimo_anuncio = 0.0

        self.SetBackgroundColour(wx.Colour(0, 0, 0))
        self.SetCursor(wx.Cursor(wx.CURSOR_CROSS))
        self.SetDoubleBuffered(True)

        self.Bind(wx.EVT_PAINT, self._ao_paint)
        self.Bind(wx.EVT_LEFT_DOWN, self._ao_mouse_down)
        self.Bind(wx.EVT_MOTION, self._ao_mouse_move)
        self.Bind(wx.EVT_LEFT_UP, self._ao_mouse_up)
        self.Bind(wx.EVT_KEY_DOWN, self._ao_tecla)
        # Esc é tratado dentro do _ao_tecla (wx.EVT_ESCAPE não existe — o
        # bind fantasma derrubava o overlay com AttributeError e o recorte
        # nunca capturava)

        self.SetFocus()
        self.ShowFullScreen(True)
        _log.info("overlay de recorte FULLSCREEN aberto (%dx%d em %d,%d) — "
                  "aguardando seleção (mouse ou setas+Enter, Esc cancela)",
                  w, h, x, y)

    # ------------------------------------------------------------ pintura
    def _ao_paint(self, evt):
        dc = wx.PaintDC(self)
        dc.SetBackground(wx.Brush(wx.Colour(0, 0, 0)))
        dc.Clear()
        dc.SetBrush(wx.Brush(wx.Colour(0, 0, 0, 110)))
        dc.SetPen(wx.Pen(wx.Colour(0, 0, 0, 110)))
        dc.DrawRectangle(self.GetClientSize())

        if self.inicio and self.atual:
            x1, y1 = self.inicio
            x2, y2 = self.atual
            rx, ry = min(x1, x2), min(y1, y2)
            rw, rh = abs(x2 - x1), abs(y2 - y1)
            # "recorta" a área iluminada (desenha clara por cima)
            dc.SetBrush(wx.Brush(wx.Colour(255, 255, 255, 0)))
            dc.SetPen(wx.Pen(wx.Colour(0, 200, 255), 2))
            dc.DrawRectangle(rx, ry, rw, rh)
            # dimensões
            dc.SetTextForeground(wx.Colour(0, 255, 255))
            dc.SetFont(wx.Font(12, wx.FONTFAMILY_TELETYPE, wx.NORMAL, wx.BOLD))
            dc.DrawText(f"{rw} x {rh}", rx, max(0, ry - 24))
        elif self.atual:
            x, y = self.atual
            dc.SetPen(wx.Pen(wx.Colour(0, 200, 255), 1))
            dc.DrawLine(x, 0, x, self.GetClientSize().height)
            dc.DrawLine(0, y, self.GetClientSize().width, y)

    # ------------------------------------------------------------ mouse
    def _ao_mouse_down(self, evt):
        pos = evt.GetPosition()
        self.inicio = (pos.x, pos.y)
        self.atual = (pos.x, pos.y)
        self.Refresh()
        evt.Skip()

    def _ao_mouse_move(self, evt):
        pos = evt.GetPosition()
        self.atual = (pos.x, pos.y)
        self._anunciar_pos(pos.x, pos.y)
        self.Refresh()
        evt.Skip()

    def _ao_mouse_up(self, evt):
        if not self.inicio:
            return
        pos = evt.GetPosition()
        self._concluir(self.inicio, (pos.x, pos.y))

    # ------------------------------------------------------------ teclado
    def _ao_tecla(self, evt):
        code = evt.GetKeyCode()
        passo = PASSO_NORMAL
        if evt.ControlDown():
            passo = PASSO_GROSSO
        elif evt.ShiftDown():
            passo = PASSO_FINO

        if code == wx.WXK_RETURN or code == wx.WXK_NUMPAD_ENTER:
            pos = wx.GetMousePosition()
            if not self.inicio:
                self.inicio = (pos.x, pos.y)
                self.atual = (pos.x, pos.y)
                self.falar("first_corner_fixed", fallback=True)
            else:
                self._concluir(self.inicio, self.atual or (pos.x, pos.y))
            self.Refresh()
            return
        if code == wx.WXK_ESCAPE:
            self._cancelar()
            return

        dx, dy = 0, 0
        if code == wx.WXK_LEFT:
            dx = -passo
        elif code == wx.WXK_RIGHT:
            dx = passo
        elif code == wx.WXK_UP:
            dy = -passo
        elif code == wx.WXK_DOWN:
            dy = passo
        else:
            evt.Skip()
            return

        base = self.atual or self.inicio or (0, 0)
        novo = (base[0] + dx, base[1] + dy)
        self.atual = novo
        if not self.inicio:
            self.inicio = novo
        self._anunciar_pos(novo[0], novo[1])
        self.Refresh()

    # ------------------------------------------------------------ helpers
    def _anunciar_pos(self, x: int, y: int) -> None:
        """Fala a posição com throttle (300 ms) — a skill A11y manda."""
        agora = time.monotonic()
        if agora - self._ultimo_anuncio < 0.3:
            return
        self._ultimo_anuncio = agora
        self.falar(f"{x}, {y}", fallback=True)

    def _concluir(self, a, b):
        try:
            img = capturar_recorte(a[0], a[1], b[0], b[1])
        except Exception as e:
            _log.error("recorte falhou: %s: %s", type(e).__name__, e)
            self.falar("screenshot_failed", fallback=True)
            self.tom("erro")
            self._fechar()
            self.ao_cancelar()
            return
        self._fechar()
        self.ao_concluir(img)

    def _cancelar(self):
        self.falar("screenshot_cancelled", fallback=True)
        self._fechar()
        self.ao_cancelar()

    def _fechar(self):
        try:
            self.ShowFullScreen(False)
            self.Destroy()
        except Exception:
            pass
