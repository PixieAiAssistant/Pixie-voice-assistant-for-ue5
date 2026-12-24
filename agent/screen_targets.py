"""Which control did the user mean? Pure logic of the cursor control: names, languages, danger, private windows.

No Win32 and no pictures here, so every rule is unit-tested. A target is a dict:
{"name", "kind", "rect": (l, t, r, b), "source": "uia" | "text" | "icon", "enabled", "password", …}.
"""

from __future__ import annotations

import difflib
import re
import unicodedata

# The same button in the interface languages Pixie speaks. One row = one meaning; the user may say it in any of them.
_SAME = (
    "save|сохранить|зберегти|guardar|speichern|enregistrer|salvar|保存|저장",
    "save as|сохранить как|зберегти як|guardar como|speichern unter|enregistrer sous|salvar como|另存为|名前を付けて保存",
    "open|открыть|відкрити|abrir|öffnen|ouvrir|打开|開く|열기",
    "close|закрыть|закрити|cerrar|schließen|fermer|fechar|关闭|閉じる|닫기",
    "cancel|отмена|отменить|скасувати|cancelar|abbrechen|annuler|取消|キャンセル|취소",
    "ok|ок|окей|хорошо|готово|done|确定|確定|확인",
    "yes|да|так|sí|si|ja|oui|sim|是|はい|예",
    "no|нет|ні|nein|non|não|否|いいえ|아니요",
    "send|отправить|послать|надіслати|enviar|senden|envoyer|发送|送信|보내기",
    "delete|удалить|видалити|eliminar|borrar|löschen|supprimer|excluir|删除|削除|삭제",
    "remove|убрать|удалить|quitar|entfernen|retirer|remover|移除",
    "search|поиск|найти|искать|пошук|buscar|suchen|suche|rechercher|pesquisar|搜索|検索|검색",
    "settings|настройки|параметры|налаштування|configuración|ajustes|einstellungen|paramètres|configurações|设置|設定|설정",
    "options|параметры|опции|настройки|opciones|optionen|opções|选项|オプション|옵션",
    "file|файл|archivo|datei|fichier|arquivo|文件|ファイル|파일",
    "edit|правка|изменить|редактировать|редагувати|editar|bearbeiten|modifier|编辑|編集|편집",
    "view|вид|просмотр|вигляд|ver|ansicht|affichage|exibir|查看|表示|보기",
    "help|справка|помощь|довідка|ayuda|hilfe|aide|ajuda|帮助|ヘルプ|도움말",
    "back|назад|atrás|zurück|retour|voltar|返回|戻る|뒤로",
    "next|далее|дальше|следующий|вперед|далі|siguiente|weiter|suivant|próximo|下一步|次へ|다음",
    "forward|вперед|adelante|vorwärts|avancer|avançar|前进|進む|앞으로",
    "play|играть|воспроизвести|пуск|запустить|плей|reproducir|abspielen|lire|reproduzir|播放|再生|재생",
    "pause|пауза|приостановить|pausa|anhalten|暂停|一時停止|일시정지",
    "stop|стоп|остановить|зупинити|detener|stopp|arrêter|parar|停止|중지",
    "start|пуск|начать|старт|запустить|почати|iniciar|starten|démarrer|开始|開始|시작",
    "add|добавить|додати|añadir|agregar|hinzufügen|ajouter|adicionar|添加|追加|추가",
    "new|новый|создать|новая|новое|новий|nuevo|neu|nouveau|novo|新建|新規|새로 만들기",
    "create|создать|створити|crear|erstellen|créer|criar|创建|作成|만들기",
    "copy|копировать|скопировать|копіювати|copiar|kopieren|copier|复制|コピー|복사",
    "paste|вставить|вставити|pegar|einfügen|coller|colar|粘贴|貼り付け|붙여넣기",
    "download|скачать|загрузить|завантажити|descargar|herunterladen|télécharger|baixar|下载|ダウンロード|다운로드",
    "upload|загрузить|выгрузить|subir|hochladen|téléverser|enviar|上传|アップロード|업로드",
    "install|установить|встановити|instalar|installieren|installer|安装|インストール|설치",
    "apply|применить|застосувати|aplicar|anwenden|übernehmen|appliquer|应用|適用|적용",
    "refresh|reload|обновить|перезагрузить|оновити|actualizar|aktualisieren|actualiser|atualizar|刷新|更新|새로고침",
    "home|главная|домой|головна|inicio|startseite|accueil|início|主页|ホーム|홈",
    "log in|login|sign in|войти|вход|увійти|iniciar sesión|anmelden|se connecter|entrar|登录|ログイン|로그인",
    "menu|меню|menú|menü|菜单|メニュー|메뉴",
    "minimize|свернуть|згорнути|minimizar|minimieren|réduire|最小化|최소화",
    "maximize|развернуть|розгорнути|maximizar|maximieren|agrandir|最大化|최대화",
    "print|печать|распечатать|друк|imprimir|drucken|imprimer|打印|印刷|인쇄",
    "share|поделиться|поділитися|compartir|teilen|partager|compartilhar|分享|共有|공유",
    "buy|купить|придбати|comprar|kaufen|acheter|购买|購入|구매",
    "pay|оплатить|заплатить|сплатити|pagar|bezahlen|payer|支付|支払う|결제",
    "message|сообщение|написать сообщение|повідомлення|mensaje|nachricht|message|mensagem|消息|メッセージ|메시지",
    "content browser|контент браузер|браузер контента",
    "details|детали|подробности|свойства|detalles|détails|detalhes|细节|詳細|디테일",
    "compile|скомпилировать|компилировать|compilar|kompilieren|compiler|编译|コンパイル|컴파일",
)

# Words that say WHAT the control is, not its name: «кнопка сохранить», "the search field".
_KIND_WORDS = {
    "button": "button кнопка кнопку кнопке кнопки btn botón botao botão schaltfläche knopf bouton кнопочку",
    "field": "field поле поля строка строку строке input box textbox campo feld champ инпут",
    "tab": "tab вкладка вкладку вкладке pestaña registerkarte onglet aba",
    "menu item": "menu меню пункт item menú",
    "link": "link ссылка ссылку enlace lien",
    "checkbox": "checkbox галочка галочку флажок чекбокс casilla kontrollkästchen",
    "icon": "icon иконка иконку значок значку ícono icono symbol icône ícone",
    "combobox": "dropdown список списка выпадающий combobox",
}
_KIND_OF = {word: kind for kind, words in _KIND_WORDS.items() for word in words.split()}
_FILLER = {"the", "a", "an", "on", "in", "на", "в", "по", "с", "эту", "этот", "это", "el", "la", "le", "der", "die", "das"}

# «папка Архив», "file report.txt": the first word only says what it is.
_THING = re.compile(r"^(?:папк[аиуе]|файл\w{0,2}|ярлык\w{0,2}|карточк[аиуе]|ползунок|ползунк\w|слайдер\w?|folder|file|shortcut|card|"
                    r"slider|carpeta|archivo|ordner|datei|dossier|fichier|pasta|arquivo)\s+(?=\S)", re.IGNORECASE)

CLICKABLE = {"button", "checkbox", "combobox", "field", "link", "item", "menu item", "radio", "tab", "tree item",
             "slider", "spinner"}


def normalize(text: str) -> str:
    """Lower case, ё→е, no accelerators («&Save…» → «save»), punctuation as spaces."""
    text = unicodedata.normalize("NFKC", str(text or "")).lower().replace("ё", "е").replace("&", "")
    text = re.sub(r"\s*(?:\t|\bctrl\s*\+|\balt\s*\+|\bshift\s*\+).*$", "", text) or text      # "Save  Ctrl+S"
    return " ".join(re.sub(r"[^\w+#]+", " ", text).split())


_GROUPS: dict[str, set[int]] = {}
for _i, _row in enumerate(_SAME):
    for _word in _row.split("|"):
        _GROUPS.setdefault(normalize(_word), set()).add(_i)


def split_request(target: str) -> tuple[str, str]:
    """«кнопка Сохранить» → ("сохранить", "button"). The kind only breaks ties."""
    words = normalize(target).split()
    kind = ""
    kept = []
    for word in words:
        if word in _KIND_OF and len(words) > 1:
            kind = kind or _KIND_OF[word]
        elif word not in _FILLER:
            kept.append(word)
    if not kept:                       # the user really means «меню» / «поле»
        kept, kind = words, kind
    return " ".join(kept), kind


def _similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def _stems_match(want: list[str], have: list[str]) -> bool:
    """Every asked word is there, allowing for a case ending («настройку» ~ «настройка»)."""
    for w in want:
        for h in have:
            if w == h or (min(len(w), len(h)) >= 5 and w[:max(4, min(len(w), len(h)) - 2)]
                          == h[:max(4, min(len(w), len(h)) - 2)] and abs(len(w) - len(h)) <= 3):
                break
        else:
            return False
    return True


def name_score(want: str, name: str) -> float:
    """0..1: how well a control's name answers the asked (already normalized) name."""
    have = normalize(name)
    if not want or not have:
        return 0.0
    if want == have:
        return 1.0
    if _GROUPS.get(want, set()) & _GROUPS.get(have, set()):
        return 0.96
    w, h = want.split(), have.split()
    if len(w) == len(h) and _stems_match(w, h):
        return 0.93
    if _stems_match(w, h):             # «сохранить» in «сохранить проект»: the more extra words, the weaker
        return max(0.62, 0.9 - 0.05 * (len(h) - len(w)))
    groups = _GROUPS.get(want, set())
    if groups and len(h) <= 4:         # «сохранить» against "Save project"
        for size in (1, 2):
            for i in range(len(h) - size + 1):
                if _GROUPS.get(" ".join(h[i:i + size]), set()) & groups:
                    return max(0.62, 0.84 - 0.05 * (len(h) - size))
    ratio = _similar(want, have)       # OCR slips: «Сохранитъ», "Setings"
    return ratio * 0.95 if ratio >= 0.8 and min(len(want), len(have)) >= 4 else 0.0


ACCEPT = 0.62
_CLEAR_LEAD = 0.06


def rank(target: str, elements: list[dict]) -> list[tuple[float, dict]]:
    """The controls that answer the request, best first; duplicates of one spot are merged."""
    want, kind = split_request(target)
    full = normalize(target)
    target = _THING.sub("", target.strip())
    thing = normalize(target)
    # «заметка.txt» while Explorer hides the extensions.
    bare = normalize(re.sub(r"\.\w{1,5}$", "", target.strip())) if re.search(r"\w\.\w{1,5}$", target.strip()) else ""
    scored = []
    for el in elements:
        base = max(name_score(want, el.get("name", "")), name_score(full, el.get("name", "")),
                   0.9 * name_score(want, el.get("help", "")),
                   0.93 * name_score(thing, el.get("name", "")) if thing != full else 0.0,
                   0.9 if bare and bare == normalize(el.get("name", "")) else 0.0)
        if base < ACCEPT:
            continue
        has = el.get("kind", "")
        if has in CLICKABLE:
            base += 0.05
        elif has in ("group", "document", "other") and el.get("source") == "uia":
            base -= 0.08               # a container named like its button
        if kind and (has == kind or (kind == "icon" and has in ("image", "icon", "button"))):
            base += 0.05
        if not el.get("enabled", True):
            base -= 0.04
        scored.append((base + 0.02 * el.get("layer", 0), el))
    scored.sort(key=lambda s: (-s[0], area(s[1]["rect"])))
    result: list[tuple[float, dict]] = []
    for score, el in scored:
        if not any(_same_spot(el["rect"], other["rect"]) for _s, other in result):
            result.append((score, el))
    return result


def area(rect) -> int:
    return max(0, rect[2] - rect[0]) * max(0, rect[3] - rect[1])


def _same_spot(a, b) -> bool:
    """One control reported twice: a label inside its button."""
    left, top, right, bottom = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    shared = area((left, top, right, bottom)) if right > left and bottom > top else 0
    return shared > 0.7 * max(1, min(area(a), area(b)))


def _one_thing(close: list[dict]) -> bool:
    """A picture with its own caption beside or under it (a contact, a tile): two controls, one thing to press."""
    if len(close) != 2 or {el.get("kind") for el in close} != {"image", "text"} or \
            normalize(close[0]["name"]) != normalize(close[1]["name"]):
        return False
    a, b = close[0]["rect"], close[1]["rect"]
    reach = 0.6 * max(a[3] - a[1], b[3] - b[1])
    across, down = max(a[0], b[0]) - min(a[2], b[2]), max(a[1], b[1]) - min(a[3], b[3])
    return (across <= reach and down < 0) or (down <= reach and across < 0)


def decide(ranked: list[tuple[float, dict]]) -> tuple[dict | None, list[dict]]:
    """(the one to act on, []) or (None, the equal candidates to choose from)."""
    if not ranked:
        return None, []
    best = ranked[0][0]
    close = [el for score, el in ranked if best - score < _CLEAR_LEAD]
    if len(close) > 1:                 # «Громкость» written next to the slider «Громкость»: the caption is not a rival
        controls = [el for el in close if el.get("kind") in CLICKABLE]
        if len(controls) == 1 and all(el.get("kind") == "text" and normalize(el["name"]) == normalize(controls[0]["name"])
                                      for el in close if el is not controls[0]):
            return controls[0], []
        if _one_thing(close):
            return close[0], []
    return (close[0], []) if len(close) == 1 else (None, close[:9])


# ------------------------------------------------------------------------------------------------ safety
_DANGER = (
    ("pay", r"\bpay\b|\bbuy\b|purchase|checkout|place order|order now|subscribe|оплат|купить|заплат|оформить заказ|"
            r"подписаться за|перевести деньги|сплатити|придбати|pagar|comprar|bezahlen|kaufen|kostenpflichtig|payer|"
            r"acheter|支付|购买|付款|購入|支払|注文|결제|구매"),
    ("delete", r"\bdelete\b|\berase\b|\bwipe\b|uninstall|empty (?:the )?(?:recycle )?bin|factory reset|удал|стереть|"
               r"очистить корзину|деинсталл|сбросить (?:пк|компьютер|все)|видалити|eliminar|borrar|löschen|"
               r"deinstall|supprimer|désinstaller|excluir|删除|卸载|削除|アンインストール|삭제|제거"),
    ("format", r"\bformat(?: drive| disk)?\b(?! (?:text|painter|cells))|форматировать|formatear|formatieren|格式化"),
    ("send", r"\bsend\b|\bpublish\b|\bpost\b|\btweet\b|submit|отправ|послать|опублик|надіслати|enviar|publicar|"
             r"senden|absenden|veröffentlich|envoyer|publier|发送|发布|提交|送信|投稿|보내기|게시"),
    ("power", r"shut ?down|\brestart\b|\breboot\b|sign ?out|log ?out|завершение работы|завершить работу|выключить|"
              r"перезагрузить (?:пк|компьютер)|перезагрузка|выйти из (?:аккаунта|системы|учетной)|вимкнути|apagar|"
              r"herunterfahren|neu starten|abmelden|éteindre|redémarrer|déconnexion|desligar|关机|重启|シャットダウン|"
              r"再起動|종료|재시작"),
    ("discard", r"don ?t save|discard|не сохранять|не зберігати|no guardar|nicht speichern|ne pas enregistrer|"
                r"não salvar|不保存|保存しない|저장 안 함"),
    ("security", r"\ballow\b.*\b(?:access|app)|grant|disable (?:protection|firewall|antivirus)|разрешить доступ|"
                 r"отключить (?:защиту|брандмауэр|антивирус)"),
)
_DANGER_RE = [(kind, re.compile(pattern)) for kind, pattern in _DANGER]
_GENERIC_YES = {"ok", "ок", "yes", "да", "так", "continue", "продолжить", "confirm", "подтвердить", "apply", "ja", "oui",
                "si", "sim", "确定", "是", "はい", "확인", "예", "далее", "next", "accept", "принять"}


def danger(name: str, around: str = "") -> str:
    """Kind of a serious action behind this control, '' for an ordinary one. `around` = the texts of the dialog it is
    in: «Да» under «Удалить навсегда?» is a deletion."""
    label = normalize(name)
    for kind, pattern in _DANGER_RE:
        if pattern.search(label):
            return kind
    if label in _GENERIC_YES and around:
        context = normalize(around)[:1500]
        for kind, pattern in _DANGER_RE:
            if kind != "send" and pattern.search(context):
                return kind
    return ""


_YES = re.compile(r"\b(?:да|ага|угу|давай|подтвержда\w*|конечно|точно|верно|можно|жми|нажимай|отправляй|удаляй|разреша\w*|"
                  r"yes|yeah|yep|sure|confirm\w*|go ahead|do it|ok|okay|ок|окей|так|sí|si|claro|ja|jawohl|oui|sim|"
                  r"vas-y|d'accord)\b|是|好|确认|はい|お願い|네|예|좋아|हाँ|हां|ठीक", re.IGNORECASE)
_NO = re.compile(r"\b(?:нет|не|стой|стоп|отмен\w*|подожди|погоди|no|nope|don'?t|stop|cancel|wait|ні|nein|nicht|non|não|"
                 r"pas|espera|halt)\b|不|别|いいえ|やめ|아니|취소|नहीं|मत|रुक", re.IGNORECASE)


def is_yes(words: str) -> bool:
    """An explicit agreement; anything with a «no» in it is not one."""
    text = str(words or "")
    return bool(_YES.search(text)) and not _NO.search(text)


# Windows whose content must not leave the PC and which Pixie never operates.
_PRIVATE_EXES = {
    "1password", "bitwarden", "keepass", "keepassxc", "lastpass", "dashlane", "keeperpasswordmanager", "nordpass",
    "roboform", "enpass", "protonpass", "proton pass", "credentialuibroker", "consent", "ledger live", "trezor suite",
    "exodus", "electrum",
}
_PRIVATE_TITLES = re.compile(r"credential manager|диспетчер учетных данных|windows security.*(?:pin|password)|"
                             r"безопасность windows|администратор учетных данных", re.IGNORECASE)


def is_private_window(exe: str, title: str = "") -> bool:
    stem = re.sub(r"\.exe$", "", str(exe or "").lower().replace("\\", "/").split("/")[-1])
    return stem in _PRIVATE_EXES or bool(_PRIVATE_TITLES.search(str(title or "").lower().replace("ё", "е")))


def describe(elements: list[dict], limit: int = 60) -> str:
    """A short readable list of what can be pressed, controls before plain text, reading order inside."""
    seen: set[tuple[str, str]] = set()
    rows = []
    order = sorted(elements, key=lambda e: (e.get("kind") not in CLICKABLE, e["rect"][1] // 12, e["rect"][0]))
    for el in order:
        name = " ".join(str(el.get("name", "")).split())[:60]
        key = (el.get("kind", ""), name)
        if not name or key in seen or (el.get("kind") in ("group", "document", "other", "custom")):
            continue
        seen.add(key)
        rows.append(f"{el.get('kind') or 'text'} «{name}»" + ("" if el.get("enabled", True) else " (disabled)"))
        if len(rows) >= limit:
            break
    return "; ".join(rows)
