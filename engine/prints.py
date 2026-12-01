"""Captura de telas do Eternal Recorder: tela inteira, janela e recorte.

## Por que módulo próprio (e não o libobs)

A gravação usa o libobs por uma razão: vídeo contínuo com encoder. Um PRINT é
um único quadro — abrir o motor do libobs (contexto D3D11 inteiro) para pegar
um frame é matar uma mosca com canhão e ainda paga o aquecimento do WGC. O
caminho nativo do Windows é mais rápido, sem GPU extra e sem estado:

- **Tela inteira / monitor**: `BitBlt` do DC do monitor (`CreateDCW` com o
  device name do EnumDisplayMonitors). Captura o que está na tela REAL,
  inclusive overlays de hardware (não é WGC: não precisa de contrato por app).
- **Janela**: `PrintWindow` com `PW_RENDERFULLCONTENT` (0x2). É o único método
  que captura janela COM conteúdo de GPU (Chrome, jogos UWP) e é o mesmo
  mecanismo que a skill de captura aponta como caminho para janela cloaked —
  funciona mesmo quando a janela está coberta por outra.
- **Recorte**: tela inteira + crop pelo retângulo arrastado (overlay
  fullscreen translúcido com "lupa" de ampliador, igual ao Win+Shift+S).

## Acessibilidade (o app é para cegos)

- Tela inteira e janela ativa: SEM diálogo — o atalho dispara, o tom toca e a
  fala anuncia "Captura salva em …". Janela ativa = GetForegroundWindow.
- Recorte: overlay com crosshair. Para quem usa leitor de tela o recorte é
  guiado por fala: "Mova o mouse, Enter fixa o primeiro canto, Enter de novo
  fixa o segundo, Esc cancela" — e o Enter É capturado globalmente pelo
  próprio módulo (RegisterHotKey não serve aqui porque o overlay tem foco;
  usa um hook de teclado WH_KEYBOARD que devolve o controle ao Esc).
  O arquivo sai com o retângulo normalizado (ordem dos cantos tanto faz).
- Tudo fala pelo mesmo `speech` da UI (async, não trava o atalho).

## Pasta e nome

`Imagens do Windows` ( Pictures ) — `Screenshots/Eternal Capture 2026-12-01
10-30-00.png`, o mesmo esquema do Win+PrintScreen (uma pasta por dia não: o
Windows usa uma pasta Screenshots única; seguimos o mesmo padrão para o
explorador do usuário achar pelo hábito). Config permite trocar
(`print_pasta`, `print_formato` png/jpg).

## Teclado (Armadilha 19 da skill)

O atalho é registrado no `GerenciadorAtalhos` existente (RegisterHotKey +
EVT_HOTKEY), com as ações `print_full`, `print_window`, `print_region` —
configuráveis na aba Configurações. Tecla nua não é permitida (sequestra o
teclado); o padrão vem com modificador.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from pathlib import Path

from engine.logs import logger

_log = logger("engine.prints")

# ── Win32 ──────────────────────────────────────────────────────────────
u32 = ctypes.WinDLL("user32", use_last_error=True)
g32 = ctypes.WinDLL("gdi32", use_last_error=True)
u32.GetSystemMetrics.argtypes = [ctypes.c_int]

SRCCOPY = 0x00CC0020
PW_RENDERFULLCONTENT = 0x00000002
DIB_RGB_COLORS = 0
BI_RGB = 0
BI_BITFIELDS = 3

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    class _BMI(ctypes.Union):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", ctypes.c_void_p)]
    _anonymous_ = ("u",)
    _fields_ = [("u", _BMI)]


class RECT(wintypes.RECT):
    @property
    def largura(self) -> int:
        return self.right - self.left

    @property
    def altura(self) -> int:
        return self.bottom - self.top


# ── monitores ──────────────────────────────────────────────────────────
class MONITORINFOEXW(ctypes.Structure):
    """wintypes.MONITORINFOEXW não existe em todas as versões do Python."""
    class _RECT(wintypes.RECT):
        pass
    _fields_ = [("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
                ("szDevice", wintypes.WCHAR * 32)]


def monitores() -> list[dict]:
    """Lista os monitores: {device, rect, primario} — ordem estável."""
    saida: list[dict] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HMONITOR, wintypes.HDC,
                        ctypes.POINTER(RECT), ctypes.c_void_p)
    def cb(hmon, hdc, rect, _lp):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(mi)
        if u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            saida.append({
                "device": mi.szDevice,
                "rect": RECT(mi.rcMonitor.left, mi.rcMonitor.top,
                             mi.rcMonitor.right, mi.rcMonitor.bottom),
                "primario": bool(mi.dwFlags & 1),
            })
        return True

    u32.EnumDisplayMonitors(None, None, cb, 0)
    return saida


def rect_monitor(indice: int = 0) -> RECT:
    """RECT do monitor N (0 = primário). Cai no virtual screen se errar."""
    ms = monitores()
    if 0 <= indice < len(ms):
        return ms[indice]["rect"]
    return RECT(u32.GetSystemMetrics(SM_XVIRTUALSCREEN),
                u32.GetSystemMetrics(SM_YVIRTUALSCREEN),
                u32.GetSystemMetrics(SM_XVIRTUALSCREEN) + u32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
                u32.GetSystemMetrics(SM_YVIRTUALSCREEN) + u32.GetSystemMetrics(SM_CYVIRTUALSCREEN))


# ── captura de retângulos em pixels ────────────────────────────────────
def _capturar_rect(rect: RECT):
    """BitBlt do retângulo TELA -> HBITMAP. Devolve (hdc_mem, hbitmap, bits, w, h)."""
    w, h = rect.largura, rect.altura
    if w <= 0 or h <= 0:
        raise ValueError(f"retângulo vazio: {w}x{h}")

    hdc_tela = u32.GetDC(None)
    hdc_mem = g32.CreateCompatibleDC(hdc_tela)
    hbitmap = g32.CreateCompatibleBitmap(hdc_tela, w, h)
    antigo = g32.SelectObject(hdc_mem, hbitmap)

    ok = g32.BitBlt(hdc_mem, 0, 0, w, h, hdc_tela, rect.left, rect.top,
                    SRCCOPY)
    if not ok:
        g32.SelectObject(hdc_mem, antigo)
        g32.DeleteObject(hbitmap)
        g32.DeleteDC(hdc_mem)
        u32.ReleaseDC(None, hdc_tela)
        raise OSError(f"BitBlt falhou (erro {ctypes.get_last_error()})")

    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = w
    bmi.bmiHeader.biHeight = -h            # top-down
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = BI_RGB
    buf = ctypes.create_string_buffer(w * h * 4)
    g32.GetDIBits(hdc_mem, hbitmap, 0, h, buf, ctypes.byref(bmi), DIB_RGB_COLORS)

    g32.SelectObject(hdc_mem, antigo)
    g32.DeleteObject(hbitmap)
    g32.DeleteDC(hdc_mem)
    u32.ReleaseDC(None, hdc_tela)
    return buf, w, h


def _bits_para_pil(buf, w: int, h: int, cursor: bool = True):
    """Buffer BGRA top-down -> PIL Image (RGBA), com o cursor desenhado."""
    from PIL import Image

    img = Image.frombuffer("RGBA", (w, h), buf.raw, "raw", "BGRA", 0, 1)
    # BGRA -> RGBA real (o frombuffer deixa os canais trocados)
    r, g, b, a = img.split()
    img = Image.merge("RGBA", (b, g, r, a))
    if cursor:
        img = _desenhar_cursor(img, None)
    return img


class _CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hCursor", wintypes.HANDLE),
                ("ptScreenPos", wintypes.POINT)]


# ── capturas públicas ──────────────────────────────────────────────────
def capturar_tela(indice_monitor: int = 0, cursor: bool = True):
    """Captura o monitor inteiro. Devolve PIL Image RGBA."""
    rect = rect_monitor(indice_monitor)
    buf, w, h = _capturar_rect(rect)
    img = _bits_para_pil(buf, w, h, cursor=False)
    if cursor:
        img = _cursor_na_img(img, rect.left, rect.top)
    return img


def _cursor_na_img(img, ox: int, oy: int):
    """Versão com offset (recorte/monitor): cola o cursor em coords da imagem."""
    try:
        ci = _CURSORINFO()
        ci.cbSize = ctypes.sizeof(ci)
        if not u32.GetCursorInfo(ctypes.byref(ci)) or not ci.flags:
            return img
        x, y = ci.ptScreenPos.x - ox, ci.ptScreenPos.y - oy
        ic = wintypes.ICONINFO()
        if not u32.GetIconInfo(ci.hCursor, ctypes.byref(ic)):
            return img
        w_, h_ = 64, 64
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w_
        bmi.bmiHeader.biHeight = -h_
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        buf = ctypes.create_string_buffer(w_ * h_ * 4)
        hdc_mem = g32.CreateCompatibleDC(None)
        got = g32.GetDIBits(hdc_mem, ic.hbmColor, 0, h_, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
        g32.DeleteDC(hdc_mem)
        if not got:
            g32.DeleteObject(ic.hbmColor)
            g32.DeleteObject(ic.hbmMask)
            return img
        from PIL import Image
        cur = Image.frombuffer("RGBA", (w_, h_), buf.raw, "raw", "BGRA", 0, 1)
        cr, cg, cb, ca = cur.split()
        cur = Image.merge("RGBA", (cb, cg, cr, ca))
        if x >= 0 and y >= 0 and x < img.width and y < img.height:
            img.paste(cur, (x, y), cur)
        g32.DeleteObject(ic.hbmColor)
        g32.DeleteObject(ic.hbmMask)
    except Exception:
        pass
    return img


def capturar_janela(hwnd: int, cursor: bool = True):
    """Captura UMA janela pelo hwnd (PrintWindow com conteúdo de GPU)."""
    if not u32.IsWindow(wintypes.HWND(hwnd)):
        raise ValueError("janela não existe mais (hwnd inválido)")

    r = RECT()
    u32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    w, h = max(1, r.largura), max(1, r.altura)

    hdc_janela = u32.GetWindowDC(wintypes.HWND(hwnd))
    hdc_mem = g32.CreateCompatibleDC(hdc_janela)
    hbitmap = g32.CreateCompatibleBitmap(hdc_janela, w, h)
    antigo = g32.SelectObject(hdc_mem, hbitmap)

    # PW_RENDERFULLCONTENT: captura conteúdo de GPU/DirectComposition (o
    # BitBlt puro sai preto em Chrome/Edge/jogos UWP)
    ok = u32.PrintWindow(wintypes.HWND(hwnd), hdc_mem, PW_RENDERFULLCONTENT)
    if not ok:
        # fallback: BitBlt clássico (janelas antigas GDI)
        ok = g32.BitBlt(hdc_mem, 0, 0, w, h, hdc_janela, 0, 0, SRCCOPY)
    if not ok:
        g32.SelectObject(hdc_mem, antigo)
        g32.DeleteObject(hbitmap)
        g32.DeleteDC(hdc_mem)
        u32.ReleaseDC(wintypes.HWND(hwnd), hdc_janela)
        raise OSError("PrintWindow e BitBlt falharam na janela")

    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = w
    bmi.bmiHeader.biHeight = -h
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    buf = ctypes.create_string_buffer(w * h * 4)
    g32.GetDIBits(hdc_mem, hbitmap, 0, h, buf, ctypes.byref(bmi), DIB_RGB_COLORS)

    g32.SelectObject(hdc_mem, antigo)
    g32.DeleteObject(hbitmap)
    g32.DeleteDC(hdc_mem)
    u32.ReleaseDC(wintypes.HWND(hwnd), hdc_janela)

    from PIL import Image
    img = Image.frombuffer("RGBA", (w, h), buf.raw, "raw", "BGRA", 0, 1)
    rr, gg, bb, aa = img.split()
    img = Image.merge("RGBA", (bb, gg, rr, aa))
    return img


def capturar_recorte(x1: int, y1: int, x2: int, y2: int,
                     cursor: bool = True):
    """Captura o retângulo da tela dado por dois cantos (ordem tanto faz)."""
    left, top = min(x1, x2), min(y1, y2)
    right, bottom = max(x1, x2), max(y1, y2)
    rect = RECT(left, top, right, bottom)
    buf, w, h = _capturar_rect(rect)
    img = _bits_para_pil(buf, w, h, cursor=False)
    if cursor:
        img = _cursor_na_img(img, left, top)
    return img


# ── salvar ─────────────────────────────────────────────────────────────
def pasta_padrao() -> Path:
    """Imagens do Windows (Pictures)\\Screenshots — igual ao Win+PrintScreen."""
    try:
        # SHGetKnownFolderPath FOLDERID_Screenshots {b7be...} nem toda build
        # tem; cair para Pictures
        from ctypes import oledll
        buf = ctypes.create_unicode_buffer(260)
        FOLDERID_Pictures = ctypes.c_buffer(
            b"\x33\xe2\x31\x42\x8b\xf1\x42\x69\xa7\xdb\xd3\x5f\x8c\x3a\x2f\x4a")
        oledll.shell32.SHGetKnownFolderPath(
            ctypes.c_char_p(bytes.fromhex("4231e233f18b6942a7dbd35f8c3a2f4a")),
            0, None, ctypes.byref(buf))
        return Path(buf.value) / "Screenshots"
    except Exception:
        return Path.home() / "Pictures" / "Screenshots"


def salvar(img, pasta: Path | None = None, formato: str = "png",
           prefixo: str = "Eternal Capture") -> Path:
    """Salva com nome não-colidível: Eternal Capture 2026-12-01 10-30-00.png"""
    pasta = Path(pasta) if pasta else pasta_padrao()
    pasta.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H-%M-%S")
    ext = "png" if (formato or "png").lower() == "png" else "jpg"
    caminho = pasta / f"{prefixo} {stamp}.{ext}"
    i = 1
    while caminho.exists():
        caminho = pasta / f"{prefixo} {stamp} ({i}).{ext}"
        i += 1
    if ext == "png":
        img.save(caminho, "PNG")
    else:
        # jpg não tem alfa
        img.convert("RGB").save(caminho, "JPEG", quality=92)
    _log.info("captura salva: %s (%dx%d, %d bytes)", caminho,
              img.width, img.height, caminho.stat().st_size)
    return caminho
