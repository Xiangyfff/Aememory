import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


Scene = Literal[
    "map", "terminal", "character-event-convene", "weapon-event-convene", "inventory", "character", "shop", "activities", "overworld",
]
SceneCategory = Literal["武器", "饰品", "推荐活动", "周期活动", "常驻活动"]
VisualEvidence = Literal["current_scene", "recent_scene", "past_detail_unavailable", "map_ocr", "image"]
SCENE_LABELS: dict[Scene, str] = {
    "map": "地图", "terminal": "终端", "character-event-convene": "角色活动招募",
    "weapon-event-convene": "武器活动招募", "inventory": "背包",
    "character": "角色详情", "shop": "商城", "activities": "活动", "overworld": "大世界",
}
SCENE_CATEGORIES = {"inventory": {"武器", "饰品"}, "activities": {"推荐活动", "周期活动", "常驻活动"}}
CURRENT_MAX_AGE_MS = 5_000
RECENT_MAX_AGE_MS = 120_000


class SnapshotModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class ConfirmedScene(SnapshotModel):
    status: Literal["confirmed"]
    scene: Scene
    category: SceneCategory | None = None
    observed_at: int = Field(gt=0)
    verified_at: int = Field(gt=0)

    @model_validator(mode="after")
    def validate_category(self):
        if self.category is not None and self.category not in SCENE_CATEGORIES.get(self.scene, ()):
            raise ValueError("Invalid category for scene")
        return self


class UnconfirmedScene(SnapshotModel):
    status: Literal["recognizing", "unknown", "unavailable"]


class SceneEvent(SnapshotModel):
    scene: Scene
    observed_at: int = Field(gt=0)
    last_seen_at: int = Field(gt=0)


class WorldSnapshot(SnapshotModel):
    capture_id: str = Field(pattern=r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
    source: Literal["local_ocr", "local_vision"]
    captured_at: int = Field(gt=0)
    current: Annotated[ConfirmedScene | UnconfirmedScene, Field(discriminator="status")]
    recent: list[SceneEvent] = Field(max_length=8)

    def current_scene(self) -> Scene | None:
        current = self.current
        if (isinstance(current, ConfirmedScene) and current.observed_at <= current.verified_at <= self.captured_at
                and self.captured_at - current.verified_at <= CURRENT_MAX_AGE_MS):
            return current.scene
        return None

    def recent_scenes(self) -> list[Scene]:
        return [event.scene for event in self.recent
                if event.observed_at <= event.last_seen_at <= self.captured_at
                and self.captured_at - event.last_seen_at <= RECENT_MAX_AGE_MS]


def parse_world_snapshot(value: object, now_ms: int) -> WorldSnapshot | None:
    if not isinstance(value, dict):
        return None
    try:
        snapshot = WorldSnapshot.model_validate(value)
    except ValidationError:
        return None
    if not 0 <= now_ms - snapshot.captured_at <= CURRENT_MAX_AGE_MS:
        return None
    if any(newer.observed_at < older.observed_at for newer, older in zip(snapshot.recent, snapshot.recent[1:])):
        return None
    return snapshot


_SCENE_ALIASES: dict[str, Scene] = {
    **{label: scene for scene, label in SCENE_LABELS.items()},
    "武器卡池": "weapon-event-convene", "活动页": "activities", "角色详情": "character",
}
_CONVENE_ALIASES = ("招募界面", "卡池界面")
_SCENE_TERMS = "|".join((*_SCENE_ALIASES, *_CONVENE_ALIASES))
_PAST = r"(?:刚才|刚刚|刚刚才|上一刻)"
_CURRENT_QUESTION = re.compile(
    r"(?:现在|当前|此刻)?(?:我|我们|这)?(?:现在|当前)?(?:是|在|处于|显示的?是|打开的?是)?"
    r"(?:在哪|哪里|哪个|哪一个|什么|哪种)(?:个)?(?:游戏)?(?:界面|页面|菜单)(?:啊|呀|呢)?"
)
_PAST_QUESTION = re.compile(
    rf"(?:(?:我|我们)?{_PAST}(?:我|我们)?(?:打开的?是|在|是|看到的?是|切到)|(?:上一个|前一个)(?:界面|页面)(?:是)?)"
    r"(?:在哪|哪个|哪一个|什么|啥)(?:个)?(?:界面|页面|菜单)?(?:啊|呀|呢)?"
)
_PAST_VISIT = re.compile(
    rf"(?:我|我们)?{_PAST}(?:我|我们)?(?:有没有|有)?(?:打开|进入|进|回到|到|看到|看|切到)(?:过|了)?"
    rf"({_SCENE_TERMS})(?:吗|没有|没|对吗|是不是)?"
)
_PAST_DETAIL = re.compile(
    rf"(?:你(?:还)?记得)?(?:我|我们)?{_PAST}(?:我|我们)?(?:的|打开的|看的|看到的|那个|那张)*"
    rf"(?:{_SCENE_TERMS}|画面|截图|卡池|探索度|区域|信标)"
    r"(?:里面|上面|里|上|中|的)?(?:还|具体|一共)?(?:显示|写|有|卖|是|剩|探索度|区域名|角色|账号|名字|什么|多少|哪个|谁|多远|离我).+"
)
_PAST_LOCATION = re.compile(rf"(?:我|我们)?{_PAST}(?:我|我们)?(?:在|到了|所在)(?:哪个|哪一个|什么)(?:区域|地点|地方|位置)")


def answer_from_world(question: str, world: WorldSnapshot) -> tuple[str, VisualEvidence] | None:
    text = re.sub(r"[\s，。？！,.?!]+", "", question)
    if _CURRENT_QUESTION.fullmatch(text):
        scene = world.current_scene()
        if scene is None:
            return None
        category = world.current.category if isinstance(world.current, ConfirmedScene) else None
        label = SCENE_LABELS[scene]
        if category:
            return f"你现在在{label}的{category}页。", "current_scene"
        return f"你现在在{label}{'界面' if scene != 'overworld' else ''}。", "current_scene"
    match = _PAST_VISIT.fullmatch(text)
    if match:
        if match[1] in _CONVENE_ALIASES:
            for scene in world.recent_scenes():
                if scene in ("character-event-convene", "weapon-event-convene"):
                    return f"刚才看到过{SCENE_LABELS[scene]}界面。", "recent_scene"
            return "近期没有确认到招募界面。", "recent_scene"
        scene = _SCENE_ALIASES[match[1]]
        label = SCENE_LABELS[scene]
        answer = f"刚才看到过{label}界面。" if scene in world.recent_scenes() else f"近期没有确认到{label}界面。"
        return answer, "recent_scene"
    if _PAST_QUESTION.fullmatch(text):
        recent = world.recent_scenes()
        if recent and recent[0] == world.current_scene():
            recent = recent[1:]
        return (f"之前确认到的是{SCENE_LABELS[recent[0]]}界面。" if recent else "我没有确认到更早的界面。"), "recent_scene"
    if _PAST_DETAIL.fullmatch(text) or _PAST_LOCATION.fullmatch(text):
        return "我没有当时的画面，确认不了那个细节。", "past_detail_unavailable"
    return None
