"""Diálogo de modo de captura (acessível a leitores de tela).

PrintScreen abre este diálogo:
    Modo de captura: [Capturar tela inteira ▼]   <- COMBOBOX
    [x] Sempre usar o modo selecionado (não perguntar de novo)
    [Capturar agora]  [Cancelar]

POR QUÊ COMBOBOX (o usuário pediu): uma escolha única clara; setas trocam o
item com anúncio do leitor. E por que nada dispara no combo/radio: o radio
ANTIGO capturava no EVT_RADIOBUTTON — o clique JÁ disparava a captura e
salvava o padrão sem o usuário apertar OK (erro relatado).

Fluxo:
- Abrir o diálogo e trocar o combobox = nada acontece
- Capturar agora (ou Enter) = captura o modo selecionado; se "sempre usar"
  estiver marcado, grava o padrão (o modo vem pré-selecionado na próxima)
- Esc = cancela sem salvar nem capturar
- O diálogo NÃO é filho da janela principal (pai None): abrir o diálogo não
  traz o Eternal minimizado para primeiro plano
"""
from __future__ import annotations

import wx


class DialogoModoCaptura(wx.Dialog):
    def __init__(self, pai, gerenciador, t, falar, modo_salvo: str = ""):
        self.gerenciador = gerenciador
        self.falar = falar
        super().__init__(pai, title=t("print.printScreen"),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.STAY_ON_TOP)

        s = wx.BoxSizer(wx.VERTICAL)

        rotulo = wx.StaticText(self, label=t("print.printScreen"))
        s.Add(rotulo, 0, wx.ALL, 12)

        # ── COMBOBOX de modo (o pedido: combobox, não checkbox) ──
        # O leitor lê: rótulo "Modo de captura" + o item selecionado; setas
        # trocam o item com anúncio. Escolha NÃO dispara nada.
        # LABEL: o rotulo() do a11y faz labelFor no controle — é o que liga o
        # texto ao combo (StaticText solto não é anunciado ao focar o combo).
        from ui import accessible as a11y
        rotulo_modo = a11y.rotulo(self, lambda: t("print.printMode"))
        s.Add(rotulo_modo, 0, wx.LEFT | wx.RIGHT, 16)
        self.combo_modo = wx.ComboBox(
            self, choices=[t("print.printFullScreen"),
                           t("print.printWindow"),
                           t("print.printRegion")],
            style=wx.CB_DROPDOWN | wx.CB_READONLY)
        # pré-selecionar o modo salvo (se houver); senão, tela inteira
        indice = {"tela": 0, "janela": 1, "recorte": 2}.get(modo_salvo, 0)
        self.combo_modo.SetSelection(indice)
        # TRÊS camadas de nome: labelFor + nome acessível com o item
        # selecionado embutido (leitores que não leem o valor do combo leem
        # o nome) + hint no tooltip
        self.combo_modo.SetToolTip(t("print.printMode"))
        rotulo_modo.Bind(wx.EVT_LEFT_DOWN,
                         lambda e: self.combo_modo.SetFocus())
        def _nome_combo():
            sel = self.combo_modo.GetStringSelection()
            return f"{t('print.printMode')}: {sel}"
        try:
            self.combo_modo.GetAccessible().SetName(_nome_combo())
        except Exception:
            pass
        a11y.aplicar(self.combo_modo, a11y.EscolhaAcessivel(
            self.combo_modo, t("print.printMode")))
        s.Add(self.combo_modo, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 16)

        self.chk_sempre = wx.CheckBox(self, label=self._t_chave("printAlways"))
        self.chk_sempre.SetValue(True)       # usuário pediu: salvar como padrão
        from ui.accessible import CaixaAcessivel
        CaixaAcessivel(self.chk_sempre, lambda: self._t_chave("printAlways"))
        s.Add(self.chk_sempre, 0, wx.ALL, 12)

        linha = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_capturar = wx.Button(self, wx.ID_OK, label=self._t_chave("printCaptureNow"))
        btn_cancelar = wx.Button(self, wx.ID_CANCEL, label=self._t_chave("screenshotCancelled"))
        linha.Add(self.btn_capturar, 0, wx.RIGHT, 8)
        linha.Add(btn_cancelar, 0)
        s.Add(linha, 0, wx.ALIGN_CENTER | wx.ALL, 10)

        self.SetSizerAndFit(s)
        self.combo_modo.SetFocus()

        # atalhos locais: Enter captura; Esc fecha (wx.ID_CANCEL nativo)
        self.btn_capturar.SetDefault()
        from ui.accessible import BotaoAcessivel
        BotaoAcessivel(self.btn_capturar,
                       lambda: self._k("printCaptureNow"))
        BotaoAcessivel(btn_cancelar,
                       lambda: self._k("screenshotCancelled"))

        # SEM binds de ação no combobox: trocar é só escolha — a ação
        # é SÓ no botão Capturar agora (o erro do radio era este bind)
        self.btn_capturar.Bind(wx.EVT_BUTTON,
                               lambda e: self._capturar(self._modos()))
        self.Bind(wx.EVT_CHAR_HOOK, self._char_hook)

    def _t_chave(self, chave: str) -> str:
        from ui.i18n import t
        try:
            v = t(f"print.{chave}")
            return v if v and v != f"print.{chave}" else chave
        except Exception:
            return chave

    def _modos(self) -> list[str]:
        """O modo selecionado no combobox (seleção única)."""
        indice = max(0, self.combo_modo.GetSelection())
        return [["tela", "janela", "recorte"][indice]]

    def _capturar(self, modos: list[str]) -> None:
        modo = modos[0]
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
            self._capturar(self._modos())
            return
        if code == wx.WXK_ESCAPE:
            self.falar(self._t_chave("screenshotCancelled"), interrupt=True)
            self.EndModal(wx.ID_CANCEL)
            return
        evt.Skip()
