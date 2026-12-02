"""Capturas de tela da UI: atalhos globais → captura → fala → salvar.

Fluxo de cada captura (padrão do app: fala primeiro, ação depois, fala final):

    atalho (RegisterHotKey, fora do app) ──► tom de início
        tela inteira/janela: captura DIRETA (sem diálogo — o usuário cego não
        vai caçar um botão numa janela que ele não vê)
        recorte: overlay (mouse OU teclado por setas+Enter, guiado por fala)
    salvar em Imagens\\Screenshots ──► fala "Captura salva" com o caminho

Os atalhos entram pelo GerenciadorAtalhos existente (RegisterHotKey +
EVT_HOTKEY) — funciona com qualquer app em foco, MOD_NOREPEAT, falha visível
quando a combinação está tomada.
"""
from __future__ import annotations

import ctypes

from engine import prints
from engine.config import PADRAO
from engine.logs import logger

_log = logger("ui.prints")

_u32 = ctypes.WinDLL("user32", use_last_error=True)


class GerenciadorPrints:
    """Ações de captura acionadas por atalho global ou menu."""

    def __init__(self, janela, falar, tom=None) -> None:
        self.janela = janela
        self.falar = falar            # callable(texto, interrupt=False)
        # tons reais do app (início/salvo/erro) — os mesmos da gravação.
        # self.tom("nome") chama a função certa (todas sem argumento).
        try:
            from ui import tones
            self._tons = {"inicio": tones.inicio, "salvo": tones.salvo,
                          "erro": tones.erro}
        except Exception:
            self._tons = {}
        self.tom = self._tocar_tom
        self._overlay = None
        self._hook = None

    def instalar_hook_printscreen(self) -> bool:
        """SOBREPOR o atalho do Windows: PrintScreen (sozinha/+Alt/+Shift)
        chama o Eternal e o Snipping Tool não abre.

        O RegisterHotKey NÃO ganha do hook LL do Windows 10 22H2 (que captura
        a PrintScreen antes — medido: o Snipping Tool abria JUNTO com o nosso
        atalho). O mecanismo que ganha é o mesmo dele: WH_KEYBOARD_LL que
        engole a tecla. Detalhes e regras em ui/prints_hook.py.
        """
        try:
            from ui.prints_hook import HookPrintScreen
            self._hook = HookPrintScreen(self.capturar_com_dialogo,
                                         self.capturar_com_dialogo,
                                         self.capturar_com_dialogo)
            ok = self._hook.instalar()
            if not ok:
                _log.warning("hook PrintScreen não instalou — os atalhos "
                             "Ctrl+Shift+Print/W/X continuam valendo")
            return ok
        except Exception as e:
            _log.error("hook PrintScreen falhou: %s: %s", type(e).__name__, e)
            self._hook = None
            return False

    def encerrar(self) -> None:
        try:
            if self._hook:
                self._hook.desinstalar()
        except Exception:
            pass

    def _tocar_tom(self, nome: str) -> None:
        try:
            fn = self._tons.get(nome)
            if fn:
                fn()
        except Exception as e:
            _log.error("tom %s falhou: %s: %s", nome, type(e).__name__, e)

    # ---------------------------------------------------------- traduções
    def _t(self, chave: str, fallback: str = "") -> str:
        from ui.i18n import t
        try:
            v = t(f"print.{chave}")
            return v if v and v != f"print.{chave}" else fallback
        except Exception:
            return fallback

    # ---------------------------------------------------------- pasta/formato
    def _pasta(self):
        from engine.config import carregar
        cfg = carregar()
        pasta = (cfg.get("print_pasta") or "").strip()
        return pasta or None          # None = pasta padrão do Windows

    def _formato(self) -> str:
        from engine.config import carregar
        cfg = carregar()
        fmt = (cfg.get("print_format") or "png").lower()
        return "jpg" if fmt.startswith("jpg") or fmt.startswith("jpeg") else "png"

    # ---------------------------------------------------------- salvar+falar
    def _finalizar(self, img, modo: str) -> None:
        try:
            caminho = prints.salvar(img, pasta=self._pasta(),
                                    formato=self._formato())
            self.tom("salvo")
            # fala com o CAMINHO — o usuário cego precisa saber onde foi parar
            # o arquivo sem abrir o explorador
            self.falar(f"{self._t('screenshotSaved', 'Screenshot saved')}: "
                       f"{caminho}", interrupt=True)
            _log.info("print %s salvo em %s", modo, caminho)
        except Exception as e:
            _log.error("print %s falhou: %s: %s", modo, type(e).__name__, e)
            self.tom("erro")
            self.falar(self._t("screenshotFailed", "Screenshot failed"),
                       interrupt=True)

    # ---------------------------------------------------------- ações
    def _modo_padrao(self) -> str:
        from engine.config import carregar
        cfg = carregar()
        return (cfg.get("print_modo") or "").strip()

    def _salvar_modo_padrao(self, modo: str) -> None:
        from engine.config import salvar as salvar_cfg
        try:
            cfg = __import__("engine.config", fromlist=["carregar"]).carregar()
            cfg["print_modo"] = modo
            salvar_cfg(cfg)
            _log.info("modo padrão de captura salvo: %s", modo)
        except Exception as e:
            _log.error("salvar modo padrão falhou: %s: %s",
                       type(e).__name__, e)

    def capturar_com_dialogo(self) -> None:
        """PrintScreen → SEMPRE abre o diálogo de modo.

        O modo padrão salvo ("usar sempre este modo") apenas PRÉ-MARCA o
        checkbox no diálogo — a captura só acontece quando o usuário aperta
        Capturar agora (o clique no checkbox/radio não pode capturar, erro
        já relatado). """
        # GUARDAR a janela em foco AGORA (antes de o diálogo existir): o
        # "Capturar janela ativa" do diálogo vai capturar ESTA janela — a
        # que o usuário estava usando — nunca o próprio diálogo.
        self._hwnd_antes = _u32.GetForegroundWindow()
        # SEMPRE via CallAfter — o handler do EVT_HOTKEY roda dentro do
        # processamento da fila do wx; abrir ShowModal ali dentro trava o
        # app (loop modal aninhado no despacho do hotkey, medido).
        try:
            import wx
            wx.CallAfter(self._mostrar_dialogo_modo)
        except Exception as e:
            _log.error("diálogo de modo falhou: %s: %s", type(e).__name__, e)

    def _mostrar_dialogo_modo(self) -> None:
        _log.info("_mostrar_dialogo_modo: abrindo diálogo (hwnd_antes=%s)",
                  getattr(self, "_hwnd_antes", 0))
        try:
            return self._mostrar_dialogo_interno()
        except Exception:
            # exceção dentro de CallAfter DERRUBA o app sem traceback no log
            _log.error("diálogo de modo explodiu", exc_info=True)

    def _mostrar_dialogo_interno(self) -> None:
        from ui.prints_dialogo import DialogoModoCaptura
        # pai = None: com a janela principal como pai, o ShowModal DESPERTA
        # o Eternal minimizado para primeiro plano (o usuário estava em
        # outro app — o Eternal roubava a cena inteira). O diálogo vira
        # janela própria, sem arrastar o pai.
        dlg = DialogoModoCaptura(None, self, self._t, self.falar,
                                 modo_salvo=self._modo_padrao())
        # TRAZER PARA A FRENTE COM FOCO: pelo ATALHO (app oculto), o
        # SetForegroundWindow direto FALHA (regra do Windows: processo que
        # não é primeiro plano não pode assumir) — o diálogo abre ATRÁS e o
        # leitor não anuncia nada (relato: "só fala quando o app aparece").
        # Técnica canônica: ALT fantasma libera o direito de primeiro plano,
        # aí o SetForegroundWindow funciona.
        try:
            u32 = ctypes.windll.user32
            u32.keybd_event(0x12, 0, 0, 0)          # ALT down (fantasma)
            u32.SetForegroundWindow(int(dlg.GetHandle() or 0))
            u32.keybd_event(0x12, 0, 2, 0)          # ALT up
        except Exception as e:
            _log.warning("foco do diálogo falhou: %s: %s",
                         type(e).__name__, e)
        # foco INTERNO no combo (o leitor anuncia o controle focado)
        dlg.combo_modo.SetFocus()
        dlg.ShowModal()
        dlg.Destroy()

    def capturar_tela_inteira(self) -> None:
        """Tela inteira — captura e salvamento em THREAD (o BitBlt de 4K +
        encode PNG levam centenas de ms; nunca na main thread/UI)."""
        import threading

        def trabalho():
            try:
                self.tom("inicio")
                img = prints.capturar_tela(0)
                self._finalizar(img, "tela-inteira")
            except Exception as e:
                _log.error("captura tela inteira falhou: %s: %s",
                           type(e).__name__, e)
                self.tom("erro")
                self.falar(self._t("screenshotFailed", "Screenshot failed"),
                           interrupt=True)

        threading.Thread(target=trabalho, daemon=True,
                         name="er-print-tela").start()

    def capturar_janela_ativa(self) -> None:
        """Janela em primeiro plano — captura em THREAD (PrintWindow de
        janela GPU pode demorar; nunca na main thread/UI)."""
        import threading

        def trabalho():
            try:
                self.tom("inicio")
                # o hwnd ANTES do diálogo (nunca capturar o próprio diálogo)
                hwnd = getattr(self, "_hwnd_antes", 0) \
                    or _u32.GetForegroundWindow()
                if not hwnd:
                    raise ValueError("sem janela em primeiro plano")
                img = prints.capturar_janela(hwnd)
                self._finalizar(img, "janela")
            except Exception as e:
                _log.error("captura janela falhou: %s: %s",
                           type(e).__name__, e)
                self.tom("erro")
                self.falar(self._t("screenshotFailed", "Screenshot failed"),
                           interrupt=True)

        threading.Thread(target=trabalho, daemon=True,
                         name="er-print-janela").start()

    def capturar_recorte(self) -> None:
        """Recorte com overlay (mouse ou teclado guiado por fala)."""
        if self._overlay is not None:
            return                       # já aberto: ignora (não empilhar)
        self.tom("inicio")
        self.falar(self._t("printRegionInstructions"), interrupt=True)
        try:
            from ui.prints_overlay import OverlayRecorte
        except Exception as e:
            _log.error("overlay não carregou: %s: %s", type(e).__name__, e)
            return

        def concluir(img):
            self._overlay = None
            self._finalizar(img, "recorte")

        def cancelar():
            self._overlay = None

        _log.info("recorte: criando overlay fullscreen...")
        try:
            self._overlay = OverlayRecorte(concluir, cancelar,
                                           self._falar_chave, self.tom)
            _log.info("recorte: overlay criado OK")
        except Exception:
            _log.error("overlay falhou", exc_info=True)
            self._overlay = None

    def _falar_chave(self, texto: str, fallback: bool = False) -> None:
        """Fala usada pelo overlay: aceita chave de tradução OU texto pronto.

        O overlay manda chaves (`firstCornerFixed`) ou texto cru (`128, 64`).
        """
        if fallback and " " not in texto.strip() and "," not in texto:
            # é chave de tradução
            self.falar(self._t(texto), interrupt=False)
        else:
            self.falar(texto, interrupt=False)

    # ---------------------------------------------------------- registro
    def acoes(self) -> dict:
        """As ações nomeadas para o GerenciadorAtalhos registrar globalmente.

        TODAS abrem o DIÁLOGO DE MODO (tela/janela/recorte + "usar sempre
        este modo"), exceto quando já existe modo padrão salvo — aí captura
        direto naquele modo. """
        return {
            "printFull": self.capturar_com_dialogo,
            "printWindow": self.capturar_com_dialogo,
            "printRegion": self.capturar_com_dialogo,
        }
