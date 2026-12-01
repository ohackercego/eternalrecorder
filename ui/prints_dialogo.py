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
        # PADRÃO DO PROJETO (o que o NVDA lê no painel de gravação): a11y
        # rotulo() + aplicar(EscolhaAcessivel). Sem SetName cru por cima
        # (sobrescrevia o acessível e o leitor perdia o controle).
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
        # A11Y do combo (padrão ListaAcessivel do projeto): nome no childId 0
        # ("Modo de captura: <seleção>"), childId > 0 = NATIVO — sobrescrever
        # os filhos faz o leitor anunciar "item de lista não selecionado"
        # genérico (o erro relatado) e perder a lista.
        class ComboAcessivel(wx.Accessible):
            def __init__(self, controle):
                super().__init__()
                self._controle = controle

            def GetName(self, childId):
                if childId == 0:
                    try:
                        sel = self._controle.GetStringSelection()
                        return wx.ACC_OK, (f"{t('print.printMode')}: {sel}")
                    except Exception:
                        return wx.ACC_OK, ""
                return wx.ACC_NOT_IMPLEMENTED, ""

            def GetRole(self, childId):
                if childId == 0:
                    return wx.ACC_OK, wx.ROLE_SYSTEM_COMBOBOX
                return wx.ACC_NOT_IMPLEMENTED, 0

            def GetValue(self, childId):
                if childId == 0:
                    try:
                        return wx.ACC_OK, self._controle.GetStringSelection()
                    except Exception:
                        return wx.ACC_OK, ""
                return wx.ACC_NOT_IMPLEMENTED, ""

        a11y.aplicar(self.combo_modo, ComboAcessivel(self.combo_modo))
        s.Add(self.combo_modo, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 16)

        self.chk_sempre = a11y.caixa(
            self, lambda: self._t_chave("printAlways"), valor=True)
        s.Add(self.chk_sempre, 0, wx.ALL, 12)

        linha = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_capturar = a11y.botao(
            self, lambda: self._t_chave("printCaptureNow"),
            lambda e: self._capturar(self._modos()))
        self.btn_capturar.SetDefault()
        btn_cancelar = a11y.botao(
            self, lambda: self._t_chave("screenshotCancelled"),
            lambda e: self.EndModal(wx.ID_CANCEL))
        linha.Add(self.btn_capturar, 0, wx.RIGHT, 8)
        linha.Add(btn_cancelar, 0)
        s.Add(linha, 0, wx.ALIGN_CENTER | wx.ALL, 10)

        self.SetSizerAndFit(s)
        self.combo_modo.SetFocus()

        # SEM binds de ação no combobox: trocar é só escolha — a ação
        # é SÓ no botão Capturar agora (o erro do radio era este bind)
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
