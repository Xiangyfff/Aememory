import re

TOKEN = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+")
FILLER = set("我们 你们 这个 那个 现在 一下 怎么 怎样 可以 游戏 之前 刚才 说过 什么 请问 需要 喜欢 下次 今天 昨天".split())
QUERY_FILLER = re.compile(r"我想知道|能不能|请问|请告诉我|该怎么|怎么做|怎么办|在哪里|怎么走|我们之前|上次说过|这个|那个")
MEMORY_CUE = re.compile(r"上次|上回|之前|昨天|前天|还记得|记忆|说过|说好|约好|偏好|最喜欢|接着")
GAME_CUE = re.compile(r"游戏|装备|技能|地图|任务|背包|角色|副本|挑战")
FOLLOW_UP = re.compile(r"^(?:那|它|这个|还有|然后|这项|那个)")
NOTE = re.compile(r"^\s*(?:请|帮我|麻烦你|你可以|麻烦帮我)?\s*(?:记住|记下|记一下|记录一下|记下来)[：:,，。\s]*(.+)$")
