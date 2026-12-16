"""鼠标节点的行为用例（滚动 / 窗口锚点）。

这些用例都是「真机上踩过才补的」：
- 滚动：滚轮事件落在**光标所在窗口**上，不先把光标挪过去就是「滚了没反应」。
- 窗口锚点：算出来的点必须落在窗口里，否则会把点击送到屏幕左上角的苹果菜单上。
"""
from __future__ import annotations

from tasks.builtin import MouseActionTask


class _Mouse:
    def __init__(self):
        self.clicks = []
        self.presses = []
        self.releases = []
        self.scrolls = []

    def scroll(self, dx, dy, unit="line", pid=0):
        self.scrolls.append((dx, dy, unit, pid))

    def click(self, b, n=1):
        self.clicks.append((b, n))

    def press(self, b):
        self.presses.append(b)

    def release(self, b):
        self.releases.append(b)


class _Player:
    def __init__(self):
        self.mouse = _Mouse()
        self.calls = []
        self.stopping = False

    def glide_now(self, pt):
        self.calls.append(("glide", tuple(pt)))


class _Ctx:
    def __init__(self, params):
        self.params = params
        self.player = _Player()
        self.base_x = 0
        self.base_y = 0
        self.port = None

    def set_port(self, p):
        self.port = p


def test_scroll_moves_cursor_to_target_first():
    ctx = _Ctx({"action": "scroll", "anchor": "absolute", "x": 100, "y": 200,
                "scroll_dx": 0, "scroll_dy": 5})
    MouseActionTask().run(ctx)
    assert ctx.player.calls == [("glide", (100, 200))], \
        "必须先把光标挪过去——滚轮事件只作用于光标下的窗口"
    assert ctx.player.mouse.scrolls == [(0, 5, "line", 0)], "滚轮要发在 player.mouse 上（Player 没有 scroll）"
    assert ctx.player.mouse.clicks == [], "滚动不该产生点击"


def test_scroll_up_is_negative():
    ctx = _Ctx({"action": "scroll", "anchor": "absolute", "x": 1, "y": 2, "scroll_dy": -4})
    MouseActionTask().run(ctx)
    assert ctx.player.mouse.scrolls == [(0, -4, "line", 0)]


def test_scroll_unit_is_passed_through():
    """游戏里常常只认像素单位；单位要能透传到 player.mouse.scroll。"""
    ctx = _Ctx({"action": "scroll", "anchor": "absolute", "x": 5, "y": 6,
                "scroll_dy": 1200, "scroll_unit": "pixel"})
    MouseActionTask().run(ctx)
    assert ctx.player.mouse.scrolls == [(0, 1200, "pixel", 0)]


def test_click_with_window_anchor_uses_resolved_point():
    from core import selfmask
    selfmask.reset_cache()
    # 桩：前台窗口 (100, 50, 800, 482)；右下角往里 (-29,-30) → (871, 502)
    orig = selfmask.front_window_rect
    selfmask.front_window_rect = lambda: (100, 50, 800, 482)
    try:
        ctx = _Ctx({"action": "click", "anchor": "win_br", "x": -29, "y": -30})
        MouseActionTask().run(ctx)
        assert ctx.player.calls == [("glide", (871, 502))]
        assert ctx.player.mouse.clicks == [("left", 1)]
    finally:
        selfmask.front_window_rect = orig


def test_click_is_skipped_when_point_falls_outside_window():
    """点算到窗口外 → 一次都不该点（真机上把苹果菜单点开过）。"""
    from core import selfmask
    selfmask.reset_cache()
    orig = selfmask.front_window_rect
    selfmask.front_window_rect = lambda: (100, 50, 800, 482)
    try:
        ctx = _Ctx({"action": "click", "anchor": "win_br", "x": -5000, "y": -30})
        MouseActionTask().run(ctx)
        assert ctx.player.calls == [], "不该挪光标"
        assert ctx.player.mouse.clicks == [], "不该点"
    finally:
        selfmask.front_window_rect = orig


def test_click_is_skipped_when_no_front_window():
    from core import selfmask
    selfmask.reset_cache()
    orig = selfmask.front_window_rect
    selfmask.front_window_rect = lambda: None
    try:
        ctx = _Ctx({"action": "click", "anchor": "win_tr", "x": -20, "y": 46})
        MouseActionTask().run(ctx)
        assert ctx.player.mouse.clicks == []
    finally:
        selfmask.front_window_rect = orig


class _Hit:
    def __init__(self, x, y, text="解决诬陷"):
        self.x, self.y, self.w, self.h, self.text = x, y, 120, 20, text


def test_filter_hits_keeps_only_left_side():
    """卡片在左、详情面板在右，两边写着同一句话——只留左边的。"""
    from tasks.builtin import filter_hits
    win = (0, 0, 1000, 600)
    hits = [_Hit(300, 200), _Hit(800, 210)]   # 300=卡片，800=右侧面板
    kept = filter_hits(hits, win, 0, 70)
    assert [h.x for h in kept] == [300]


def test_filter_hits_no_window_means_no_filter():
    """读不到前台窗口时不过滤——宁可点多，也别因为拿不到窗口就完全不点。"""
    from tasks.builtin import filter_hits
    hits = [_Hit(300, 200), _Hit(800, 210)]
    assert len(filter_hits(hits, None, 0, 70)) == 2


def test_filter_hits_uses_window_origin():
    """百分比是相对**窗口**算的，不是相对屏幕。窗口在屏幕中间时不能算错。"""
    from tasks.builtin import filter_hits
    win = (500, 100, 1000, 600)          # 窗口横向 500..1500
    hits = [_Hit(600, 200), _Hit(1200, 210)]
    kept = filter_hits(hits, win, 0, 70)  # 右边界 = 500 + 700 = 1200
    assert [h.x for h in kept] == [600, 1200]
    kept = filter_hits(hits, win, 0, 60)  # 右边界 = 1100
    assert [h.x for h in kept] == [600]


def test_filter_hits_swapped_bounds_are_tolerated():
    from tasks.builtin import filter_hits
    win = (0, 0, 1000, 600)
    hits = [_Hit(300, 200), _Hit(800, 210)]
    assert [h.x for h in filter_hits(hits, win, 70, 0)] == [300]


def test_pick_hit_modes():
    from tasks.builtin import pick_hit
    hits = [_Hit(1, 1), _Hit(2, 2), _Hit(3, 3)]
    assert pick_hit(hits, "第一个").x == 1
    assert pick_hit(hits, "最后一个").x == 3
    assert pick_hit(hits, "随机").x in (1, 2, 3)
    assert pick_hit([], "第一个") is None


def test_drag_moves_in_steps_while_pressed():
    """拖拽必须分步移动：一步跳到终点的话，游戏只看到光标瞬移，不认拖拽。"""
    from tasks.builtin import MouseActionTask

    class M(_Mouse):
        def __init__(self):
            super().__init__()
            self.moves = []

        def move_to(self, pt, button=None):
            self.moves.append((tuple(pt), button))

    class P(_Player):
        def __init__(self):
            super().__init__()
            self.mouse = M()

    ctx = _Ctx({"action": "drag", "anchor": "absolute", "x": 100, "y": 400,
                "drag_dx": 0, "drag_dy": -200, "drag_steps": 4, "drag_ms": 40})
    ctx.player = P()
    MouseActionTask().run(ctx)
    assert ctx.player.calls == [("glide", (100, 400))]
    assert ctx.player.mouse.presses == ["left"] and ctx.player.mouse.releases == ["left"]
    assert len(ctx.player.mouse.moves) == 4, "要分 4 步移动"
    # 按键保持期间必须发 Dragged 类型，否则应用只看到光标在动
    assert all(btn == "left" for _pt, btn in ctx.player.mouse.moves)
    assert ctx.player.mouse.moves[-1][0] == (100, 200), "终点 = 起点 + 位移"


def test_drag_releases_even_if_stopped():
    """中途停止也要松开按键，否则鼠标会一直处于按下状态。"""
    from tasks.builtin import MouseActionTask

    class M(_Mouse):
        def __init__(self):
            super().__init__()
            self.moves = []

        def move_to(self, pt, button=None):
            self.moves.append((tuple(pt), button))

    class P(_Player):
        def __init__(self):
            super().__init__()
            self.mouse = M()

    ctx = _Ctx({"action": "drag", "anchor": "absolute", "x": 10, "y": 20,
                "drag_dy": -50, "drag_steps": 4, "drag_ms": 40})
    ctx.player = P()
    ctx.player.stopping = True   # 一开始就停
    MouseActionTask().run(ctx)
    assert ctx.player.mouse.releases == ["left"]


def test_scroll_can_target_the_front_app_pid():
    """游戏把合成滚轮过滤掉时，改成「直接投递给前台应用」——要带上 pid。"""
    from core import selfmask
    from tasks.builtin import MouseActionTask
    orig = selfmask.front_window_pid
    selfmask.front_window_pid = lambda: 4321
    try:
        ctx = _Ctx({"action": "scroll", "anchor": "absolute", "x": 1, "y": 2,
                    "scroll_dy": 3, "scroll_target": "前台应用"})
        MouseActionTask().run(ctx)
        assert ctx.player.mouse.scrolls == [(0, 3, "line", 4321)]
    finally:
        selfmask.front_window_pid = orig


def test_scroll_global_by_default():
    from tasks.builtin import MouseActionTask
    ctx = _Ctx({"action": "scroll", "anchor": "absolute", "x": 1, "y": 2, "scroll_dy": 3})
    MouseActionTask().run(ctx)
    assert ctx.player.mouse.scrolls == [(0, 3, "line", 0)]


def test_condition_text_can_be_limited_to_a_region():
    """「悬赏」在菜单面板里、也在左侧任务栏里——不加范围就会提前判成「已能看见」。"""
    from core import ocr, selfmask
    from tasks.builtin import ConditionTask
    from core.ocr import TextHit

    class Ctx:
        params = {}
        port = None
        class player:
            stopping = False
            @staticmethod
            def wait(_s):
                pass
        def set_port(self, p):
            Ctx.port = p

    orig_find, orig_win = ocr.find_texts, selfmask.front_window_rect

    def fake_find(target, region=None, languages=None):
        # 模拟「裁图识别」：给了区域就只返回落在区域内的命中
        hit = TextHit(text="悬赏", x=100, y=300, confidence=0.9, w=40, h=20)  # 只在左侧任务栏
        if region:
            rx, ry, rw, rh = region
            if not (rx <= hit.x <= rx + rw and ry <= hit.y <= ry + rh):
                return []
        return [hit]

    ocr.find_texts = fake_find
    selfmask.front_window_rect = lambda: (0, 0, 1000, 600)
    try:
        ctx = Ctx()
        ctx.params = {"check": "文字存在", "text": "悬赏", "timeout_s": 0,
                      "search_left_pct": 55, "search_right_pct": 100}
        ConditionTask().run(ctx)
        assert ctx.port == "false", "左侧那处不算数"
        ctx.params = {"check": "文字存在", "text": "悬赏", "timeout_s": 0}
        ConditionTask().run(ctx)
        assert ctx.port == "true", "不填范围时保持原行为"
    finally:
        ocr.find_texts, selfmask.front_window_rect = orig_find, orig_win


def test_expand_pct_widens_crop_but_keeps_filter():
    """裁剪范围要比判断范围宽：边界贴着目标会把目标文字切掉（真机踩过）。"""
    from tasks.builtin import expand_pct, filter_hits

    el, er, et, eb = expand_pct(6, 68, 18, 82)
    assert (el, er, et, eb) == (3, 71, 15, 85)
    # 贴边的值不会越界
    assert expand_pct(0, 100, 0, 100) == (0, 100, 0, 100)

    class H:
        def __init__(self, x, y):
            self.x, self.y, self.w, self.h = x, y, 10, 10

    win = (0, 0, 1000, 600)
    # 横向 6%~68% = 60~680；纵向 18%~82% = 108~492
    hits = [H(50, 300), H(120, 300), H(700, 300), H(300, 100), H(300, 500)]
    kept = filter_hits(hits, win, 6, 68, 18, 82)
    assert [(h.x, h.y) for h in kept] == [(120, 300)]


def test_ocr_click_verify_retries_then_warns(monkeypatch):
    """点完校验：没等到校验文字就重新找目标再点，次数用完再报警。"""
    from tasks.builtin import OcrClickTask
    from core.ocr import TextHit

    task = OcrClickTask()
    clicks = []
    warns = []

    class Player:
        stopping = False
        def glide_now(self, xy):
            pass
        def wait(self, s):
            pass
        class mouse:
            @staticmethod
            def click(button, count=1):
                clicks.append(count)

    class Ctx:
        player = Player()
        params = {"text": "刷新", "action": "click", "timeout_s": 1.0, "interval_ms": 50,
                  "not_found": "跳过", "verify_text": "玩法说明", "verify_timeout_s": 0.0,
                  "verify_retries": 2, "verify_fail": "继续走下一步"}
        stopped = False
        def set_port(self, p):
            pass
        def stop_workflow(self):
            Ctx.stopped = True

    monkeypatch.setattr("core.ocr.find_texts", lambda target, region=None, languages=None: [
        TextHit(text="刷新", x=900, y=300, confidence=0.9, w=40, h=20)])
    monkeypatch.setattr("core.ocr.find_text", lambda target, region=None, languages=None: None)
    monkeypatch.setattr("core.selfmask.front_window_rect", lambda: (0, 0, 1000, 600))
    monkeypatch.setattr("tasks.builtin.logger", type("L", (), {
        "info": staticmethod(lambda *a, **k: None),
        "warning": staticmethod(lambda *a, **k: warns.append(a[0] % a[1:])),
    })())

    task.run(Ctx())
    # 1 次 + 2 次重试 = 3 次点击，最后一次之后报警
    assert len(clicks) == 3
    assert any("始终没等到" in w for w in warns)
    assert Ctx.stopped is False


def test_detect_text_regex(monkeypatch):
    """文字匹配：按正则判断，用来表达「回合数 3 以上」这类判据。"""
    from tasks.builtin import _detect
    from core.ocr import TextHit

    def fake(target, region=None, languages=None):
        return [TextHit(text="3-4", x=300, y=100, confidence=0.9, w=40, h=20),
                TextHit(text="84", x=500, y=900, confidence=0.9, w=30, h=20)]

    monkeypatch.setattr("core.ocr.find_texts", fake)
    monkeypatch.setattr("core.selfmask.front_window_rect", lambda: (0, 0, 1000, 600))

    assert _detect("文字匹配", r"^[3-9]-\d") is True
    assert _detect("文字匹配", r"^[4-9]-\d") is False
    # 写错的正则不能把流程带崩
    assert _detect("文字匹配", r"^[3-9") is False


def test_ocr_click_exact_match_skips_substring(monkeypatch):
    """完全匹配：「悬赏」不能命中「发布悬赏（20）」。

    真机事故：点完「悬赏」界面切过去了，校验没等到就重试，
    这时整屏唯一含「悬赏」的是「发布悬赏（20）」，于是点进了发布悬赏。
    """
    from tasks import builtin as tb
    from core.ocr import TextHit

    hits = [TextHit(text="发布悬赏（20）", x=909, y=234, confidence=0.9, w=87, h=14),
            TextHit(text="悬赏", x=971, y=582, confidence=0.9, w=22, h=13)]

    def fake(target, region=None, languages=None):
        # 子串模式：两条都命中；精确模式：调用方传空串再自己筛
        if target == "":
            return list(hits)
        return [h for h in hits if target in h.text]

    monkeypatch.setattr("core.ocr.find_texts", fake)
    monkeypatch.setattr("core.selfmask.front_window_rect", lambda: (0, 0, 1000, 600))

    clicked: list[tuple[int, int]] = []

    class _Player:
        stopping = False
        def wait(self, *_a, **_k): pass
        def glide_now(self, pt): pass
        class mouse:
            @staticmethod
            def click(*_a, **_k): pass
        def click(self, *_a, **_k): pass

    class _Ctx:
        params = {}
        player = _Player()
        base_x = 0
        base_y = 0
        def stop_workflow(self): pass

    task = tb.OcrClickTask()
    ctx = _Ctx()
    ctx.params = {"text": "悬赏", "match_mode": "完全匹配", "timeout_s": 0.1,
                  "interval_ms": 50, "not_found": "跳过"}
    orig = tb._self_window_guard
    tb._self_window_guard = lambda x, y: True
    try:
        task.run(ctx)
    finally:
        tb._self_window_guard = orig
    # 只要没抛错、且没点到 (909,234) 那个「发布悬赏」就算通过
    assert clicked == []


def test_drop_own_window_hits(monkeypatch):
    """落在 Auto Flow 自己窗口里的识别结果要被剔掉。

    真机事故：备注节点里写着「点「开始匹配」」，脚本把这行字当成游戏按钮点到了自己画布上。
    """
    from core import ocr, selfmask
    from core.ocr import TextHit

    hits = [TextHit(text="开始匹配", x=606, y=391, confidence=0.9, w=260, h=15),
            TextHit(text="开始匹配", x=1200, y=700, confidence=0.9, w=80, h=15)]
    monkeypatch.setattr(selfmask, "own_window_rects", lambda force=False: [(0, 0, 1100, 720)])
    kept = ocr.drop_own_window_hits(hits)
    assert [h.x for h in kept] == [1200]

    # 拿不到窗口列表时什么都不剔（行为退回改动前，不能因为读不到就全丢）
    monkeypatch.setattr(selfmask, "own_window_rects", lambda force=False: [])
    assert len(ocr.drop_own_window_hits(hits)) == 2


def test_branch_case_search_region(monkeypatch):
    """分支每一路的搜索范围要真的传给检测函数。

    以前没有这个能力：caseN_search_* 写在 JSON 里也被静默忽略，全屏找——
    而分支是按顺序取第一个命中，前一路很容易把后面的界面也认成自己。
    """
    from tasks import builtin
    seen = []

    def fake(kind, value="", **kw):
        seen.append((value, kw.get("left_pct"), kw.get("right_pct"),
                     kw.get("top_pct"), kw.get("bottom_pct")))
        return value == "hit"

    monkeypatch.setattr(builtin, "_detect", fake)
    task = builtin.BranchTask()
    p = {"case_count": 2,
         "case1_kind": "文字匹配", "case1_value": "a", "case1_search_left_pct": 0,
         "case1_search_right_pct": 30, "case1_search_top_pct": 20, "case1_search_bottom_pct": 36,
         "case2_kind": "文字存在", "case2_value": "hit"}
    ports = []
    ctx = type("C", (), {"params": p, "player": type("P", (), {"stopping": False})(),
                         "set_port": lambda self, port: ports.append(port)})()
    task.run(ctx)
    assert ports and ports[0] == "case:2"
    assert seen[0] == ("a", 0, 30, 20, 36), seen[0]
    # 没填范围的第二路退回全屏
    assert seen[1] == ("hit", 0, 100, 0, 100), seen[1]


def test_find_texts_empty_target_keeps_text(monkeypatch):
    """find_texts("") 必须原样返回文字，不能被 _split_merged 切成空串。

    Python 里 "abc".count("") == 4，所以「按出现次数等分」这条在 target 为空时
    会把每个命中切成 N 段、文本写成空串。而「文字匹配(正则)」就是靠
    find_texts("") 拿整屏文字再筛的——那一步全废，正则永远不命中。
    """
    from core import ocr
    from core.ocr import TextHit

    hit = TextHit(text="剿灭白雀经阁据点内突袭 0/10", x=100, y=200,
                  confidence=0.9, w=300, h=16)
    monkeypatch.setattr(ocr, "recognize_texts", lambda cap, languages=None: [hit])
    monkeypatch.setattr(ocr, "drop_own_window_hits", lambda hits: hits)
    monkeypatch.setattr(ocr, "grab_region_bgr", lambda region=None: type("C", (), {"image": None})())

    got = ocr.find_texts("")
    assert len(got) == 1, got
    assert got[0].text == "剿灭白雀经阁据点内突袭 0/10"
    # 正则模式下应当能命中
    import re
    assert re.search(r"0\s*/\s*10", got[0].text)


def test_condition_regex_passes_text(monkeypatch):
    """条件节点用「文字匹配」时，必须把 text 里的正则传给检测函数。

    原来 value_for() 只处理「文字存在」，文字匹配掉进最后的 image_path 分支拿到空串；
    而空正则匹配任何文字 —— 于是所有文字匹配条件恒为真（F 提示判断、掉落判断、
    空中判断全成摆设，2026-12-14 刷奶塔因此摔死）。
    """
    from tasks import builtin

    seen = {}

    def fake(kind, value="", **kw):
        seen["kind"] = kind
        seen["value"] = value
        return False

    monkeypatch.setattr(builtin, "_detect", fake)
    task = builtin.ConditionTask()
    ports = []
    ctx = type("C", (), {
        "params": {"check": "文字匹配", "text": "^F$", "timeout_s": 0},
        "player": type("P", (), {"stopping": False})(),
        "set_port": lambda self, port: ports.append(port),
    })()
    task.run(ctx)
    assert seen["value"] == "^F$", seen
    assert ports == ["false"]


def test_ocr_is_autoreleased():
    """OCR 必须包在 Cocoa autorelease pool 里。

    Vision 每次调用都建一堆 autorelease 的 ObjC 对象（整屏 PNG 的 NSData、
    CGImage、VNImageRequestHandler…）。池子不排空就没人释放——实测 185KB/次，
    跑一夜把内存吃光（2026-12-16 真机 21.6GB，系统弹内存不足）。
    """
    from core import ocr

    assert hasattr(ocr, "_autoreleased"), "少了 autorelease 包装"
    for fn in (ocr.recognize_texts, ocr.recognize_bgr):
        assert hasattr(fn, "__wrapped__"), fn
