"""Diálogo de modo de captura (acessível a leitores de tela).

PrintScreen abre este diálogo quando não há modo padrão salvo:
    [Tela inteira] [Janela ativa] [Recorte]
    [x] Usar sempre este modo (não perguntar de novo)
    [Capturar]  [Cancelar]

Fluxo completo:
- Enter no botão do modo = seleciona E captura na hora
- "Usar sempre este modo" marcado + captura = o modo vira o padrão; a
  PRÓXIMA PrintScreen captura direto (sem diálogo)
- O leitor de tela lê tudo: rótulos, dicas, o radio selecionado
- Esc cancela com fala
"""
from __future__ import annotations

import wx


class DialogoModoCaptura(wx.Dialog):
    def __init__(self, pai, gerenciador, t, falar):
        self.gerenciador = gerenciador
        self.falar = falar
        super().__init__(pai, title=t("print.printScreen"),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.STAY_ON_TOP)

        s = wx.BoxSizer(wx.VERTICAL)

        rotulo = wx.StaticText(self, label=t("print.printScreen"))
        s.Add(rotulo, 0, wx.ALL, 12)

        self.rb_tela = wx.RadioButton(self, label=t("print.printFullScreen"),
                                      style=wx.RB_GROUP)
        self.rb_janela = wx.RadioButton(self, label=t("print.printWindow"))
        self.rb_recorte = wx.RadioButton(self, label=t("print.printRegion"))
        self.rb_tela.SetValue(True)          # padrão inicial: tela inteira
        s.Add(self.rb_tela, 0, wx.LEFT | wx.RIGHT, 16)
        s.Add(self.rb_janela, 0, wx.LEFT | wx.RIGHT, 16)
        s.Add(self.rb_recorte, 0, wx.LEFT | wx.RIGHT, 16)

        self.chk_sempre = wx.CheckBox(self, label=self._t_chave("printAlways"))
        self.chk_sempre.SetValue(True)       # usuário pediu: salvar como padrão
        s.Add(self.chk_sempre, 0, wx.ALL, 12)

        linha = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_capturar = wx.Button(self, wx.ID_OK, label=self._t_chave("printCaptureNow"))
        btn_cancelar = wx.Button(self, wx.ID_CANCEL, label=self._t_chave("screenshotCancelled"))
        linha.Add(self.btn_capturar, 0, wx.RIGHT, 8)
        linha.Add(btn_cancelar, 0)
        s.Add(linha, 0, wx.ALIGN_CENTER | wx.ALL, 10)

        self.SetSizerAndFit(s)
        self.rb_tela.SetFocus()

        # atalhos locais: Enter captura; Esc fecha (wx.ID_CANCEL nativo)
        self.btn_capturar.SetDefault()

        # duplo-clique no radio = capturar direto (mouse)
        for rb, modo in ((self.rb_tela, "tela"), (self.rb_janela, "janela"),
                         (self.rb_recorte, "recorte")):
            rb.Bind(wx.EVT_RADIOBUTTON, lambda e, m=modo: self._capturar(m))

        self.btn_capturar.Bind(wx.EVT_BUTTON, lambda e: self._capturar(self._modo()))
        self.Bind(wx.EVT_CHAR_HOOK, self._char_hook)

    def _t_chave(self, chave: str) -> str:
        from ui.i18n import t
        try:
            v = t(f"print.{chave}")
            return v if v and v != f"print.{chave}" else chave
        except Exception:
            return chave

    def _modo(self) -> str:
        if self.rb_janela.GetValue():
            return "janela"
        if self.rb_recorte.GetValue():
            return "recorte"
        return "tela"

    def _capturar(self, modo: str) -> None:
        try:
            if self.chk_sempre.GetValue():
                self.gerenciador._salvar_modo_padrao(modo)
        finally:
            self.EndModal(wx.ID_OK)
            # capturar DEPOIS de fechar o diálogo (o overlay/print não pode
            # capturar o próprio diálogo)
            wx.CallAfter({
                "tela": self.gerenciador.capturar_tela_inteira,
                "janela": self.gerenciador.capturar_janela_ativa,
                "recorte": self.gerenciador.capturar_recorte,
            }.get(modo, self.gerenciador.capturar_tela_inteira))

    def _char_hook(self, evt):
        code = evt.GetKeyCode()
        if code == wx.WXK_RETURN:
            self._capturar(self._modo())
            return
        if code == wx.WXK_ESCAPE:
            self.falar(self._t_chave("screenshotCancelled"), interrupt=True)
            self.EndModal(wx.ID_CANCEL)
            return
        evt.Skip()
