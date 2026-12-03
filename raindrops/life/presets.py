from __future__ import annotations

import json
import time
from typing import Any

from ..db import Database
from .sleep import DEFAULT_SLEEP_PROFILE

# 北京邮电大学官方常规教学作息节次表（西土城 / 沙河通用）
BUPT_CLASS_PERIODS: list[dict[str, str]] = [
    {"period": "第1-2节", "start": "08:00", "end": "09:35", "slot": "上午"},
    {"period": "第3-4节", "start": "09:50", "end": "11:25", "slot": "上午"},
    {"period": "第5节", "start": "11:30", "end": "12:15", "slot": "上午"},
    {"period": "第6-7节", "start": "13:00", "end": "14:35", "slot": "下午"},
    {"period": "第8-9节", "start": "14:45", "end": "16:25", "slot": "下午"},
    {"period": "第10-11节", "start": "16:35", "end": "18:10", "slot": "下午"},
    {"period": "第12-14节", "start": "18:30", "end": "20:55", "slot": "晚上"},
]

PLACE_CATEGORIES: dict[str, str] = {
    "canteen": "校内食堂",
    "cafe": "咖啡饮品与便民",
    "academic": "教学与科研楼",
    "library": "图书馆与自习",
    "dorm": "宿舍生活区",
    "sports": "体育场馆",
    "food_outside": "校外常去馆子",
    "nearby": "周边商圈与交通",
}

BUPT_PROFILE: dict[str, Any] = {
    "school_name": "北京邮电大学",
    "campus": "西土城路校区（校本部）",
    "college": "计算机学院（国家示范性软件学院）",
    "major_grade": "研二 · 计算机科学与技术（大模型安全方向）",
    "dorm_name": "学十公寓",
    "lab_name": "教三楼 7 层实验室",
    "city": "北京市海淀区西土城路 10 号",
    "sleep_profile": dict(DEFAULT_SLEEP_PROFILE),
    "habits_summary": (
        "宿舍到新食堂步行约 3 分钟，到教三楼实验室步行约 6–8 分钟，到图书馆约 5 分钟。"
        "平时主要在教三楼实验室跑实验、读论文、写代码；午饭常错峰 11:10 左右去新四或老食堂避开排队，"
        "赶实验懒得出门时也会用企业微信「e 键订餐」叫食堂送到宿舍楼下或去买瑞幸/库迪续命。"
        "晚饭后有时去田径场慢跑或去游泳馆，周末偶尔去明光村、小西天或蓟门桥独立咖啡馆换换脑子。"
    ),
}

BUPT_PLACES: list[dict[str, Any]] = [
    {
        "category": "canteen",
        "name": "老食堂一层 · 学一餐厅",
        "short_name": "学一",
        "location_hint": "校园东北部（篮球场北侧、科研楼南侧），学生餐厅楼一层",
        "open_hours": "06:30-09:00, 11:00-13:30, 17:00-19:30",
        "items": [
            "早餐抄手（可加麻加辣，小碗/大碗）",
            "杂粮煎饼",
            "苗香掉渣饼（可加蟹排/火腿肠）",
            "现磨豆浆（2元）",
            "大锅菜盖饭（支持要半份菜）",
            "西红柿炒鸡蛋/鱼香肉丝/宫保鸡丁基本伙",
        ],
        "tags": "早餐,性价比,基本伙,半份菜,快",
        "notes": "性价比最高，早上赶课或去实验室前常买掉渣饼/杂粮煎饼配豆浆，或者吃碗加辣抄手。",
    },
    {
        "category": "canteen",
        "name": "老食堂二层 · 学二餐厅",
        "short_name": "学二",
        "location_hint": "学生餐厅楼二层",
        "open_hours": "11:00-13:30, 17:00-19:30",
        "items": [
            "淮南牛肉汤（配千张粉丝）",
            "风味米线",
            "番茄肥牛/排骨砂锅",
            "自选小碗菜",
            "黑椒鸡排盖浇饭",
        ],
        "tags": "午饭,晚饭,热汤,米线,砂锅,折中",
        "notes": "冬天冷的时候很爱去喝淮南牛肉汤或者吃砂锅，不想爬三楼也不想排新四队时的稳妥选择。",
    },
    {
        "category": "canteen",
        "name": "老食堂三层 · 楼上楼餐厅",
        "short_name": "楼上楼",
        "location_hint": "学生餐厅楼三层（风味餐厅 / 茶餐厅）",
        "open_hours": "07:00-21:00（错过饭点也常有供应）",
        "items": [
            "北邮凉面（麻酱黄瓜丝招牌一大盆，可加醋加辣）",
            "北邮鸭馅饼（外酥里嫩）",
            "大盘鸡拌面",
            "重庆小面",
            "粤式烧腊/叉烧饭",
            "湘菜小炒肉盖饭",
        ],
        "tags": "招牌,凉面,错峰,宵夜,风味多",
        "notes": "招牌北邮凉面和鸭馅饼百吃不腻；实验做晚了错过正常饭点时，楼上楼经常还能吃上热乎的。",
    },
    {
        "category": "canteen",
        "name": "综合食堂（新食堂）一/二层",
        "short_name": "新一/新二",
        "location_hint": "校园西北部，学八楼和学十公寓之间，离宿舍最近",
        "open_hours": "06:30-09:00, 11:00-13:30, 17:00-19:30",
        "items": [
            "早餐包子油条小米粥/鸡蛋灌饼",
            "中式自选炒菜（可半份）",
            "卤肉饭/照烧鸡腿盖饭",
            "油泼面/炸酱面",
        ],
        "tags": "离宿舍近,早餐,日常,快捷",
        "notes": "从学十公寓下楼走两三分钟就到，赖床或懒得跑东边时最常去。",
    },
    {
        "category": "canteen",
        "name": "综合食堂（新食堂）三层",
        "short_name": "新三",
        "location_hint": "综合食堂三层",
        "open_hours": "11:00-13:30, 17:00-20:00",
        "items": [
            "广式腊味煲仔饭",
            "铁板煎肉饭",
            "酸菜鱼小份",
            "特色地方粉面",
        ],
        "tags": "风味,煲仔饭,改善伙食",
        "notes": "想换个口味又懒得排新四长队时会上新三吃煲仔饭或酸菜鱼。",
    },
    {
        "category": "canteen",
        "name": "综合食堂（新食堂）四层 · 清真餐厅",
        "short_name": "新四",
        "location_hint": "综合食堂四层（环境好，有卡座沙发）",
        "open_hours": "11:00-13:30, 17:00-20:00",
        "items": [
            "麻辣香锅（西北风味少油香辣，招牌天花板）",
            "大盘鸡",
            "水煮牛三样",
            "大蒜烧鲶鱼",
            "兰州牛肉拉面",
        ],
        "tags": "吃辣,招牌,麻辣香锅,解馋,排队",
        "notes": "全校公认最好吃的麻辣香锅，11:30 之后排长队，一般 11:05 刚过就去或者 13:00 后错峰。",
    },
    {
        "category": "canteen",
        "name": "教工餐厅（新风味餐厅）",
        "short_name": "教工餐厅",
        "location_hint": "图书馆北面、老食堂对面",
        "open_hours": "11:15-13:15, 17:15-19:15",
        "items": [
            "招牌西红柿鸡蛋疙瘩汤",
            "煲仔娃娃菜",
            "花椒鸡",
            "清淡北方家常小炒",
        ],
        "tags": "清淡,舒服,喝汤,家常",
        "notes": "胃不舒服或想吃清淡点时会去喝一碗热疙瘩汤配煲仔娃娃菜。",
    },
    {
        "category": "cafe",
        "name": "校内饮品与便民服务点",
        "short_name": "校内瑞幸/超市/驿站",
        "location_hint": "校园生活区及教学区周边",
        "open_hours": "07:30-22:00",
        "items": [
            "瑞幸生椰拿铁/冰美式",
            "库迪拿铁",
            "蜜雪冰城柠檬水/四季春",
            "校园超市零食与酸奶",
            "企业微信「e 键订餐」食堂配送",
            "菜鸟快递驿站取件",
        ],
        "tags": "咖啡,续命,奶茶,快递,超市",
        "notes": "赶实验下午犯困会点杯冰美式或生椰拿铁；下楼顺路常去菜鸟驿站拿快递。",
    },
    {
        "category": "academic",
        "name": "教三楼（科研实验室与教室）",
        "short_name": "教三楼",
        "location_hint": "校园东南部；1–5 层教室与长年报告厅，5–9 层科研实验室，10 层计算机学院行政",
        "open_hours": "07:00-23:00（刷卡进实验室）",
        "items": [
            "7 层大模型安全实验室工位与服务器集群",
            "7 层会议室（每周课题组组会）",
            "1–5 层多媒体教室与长年报告厅",
        ],
        "tags": "实验室,上课,组会,写代码,科研",
        "notes": "平时待得最久的地方，工位上有外接屏、挂耳咖啡和常备披肩。",
    },
    {
        "category": "academic",
        "name": "新科研楼",
        "short_name": "新科研楼",
        "location_hint": "校园内东北侧，地上 12 层重点实验室大楼",
        "open_hours": "07:30-22:30",
        "items": [
            "重点实验室研讨室",
            "学术讲座与跨组交流",
        ],
        "tags": "科研,讲座,研讨",
        "notes": "偶尔去听学术报告或找合作组的同学对实验数据。",
    },
    {
        "category": "academic",
        "name": "教四楼 / 教二楼 / 主楼",
        "short_name": "教四/主楼",
        "location_hint": "校园东部及中轴线时光广场北侧（主楼 16 层）",
        "open_hours": "07:30-22:00",
        "items": [
            "教四楼阶梯教室（研课/讲座）",
            "教二楼教室与活动空间",
            "主楼与时光广场",
        ],
        "tags": "上课,教室,地标",
        "notes": "部分公共课或跨院选修课会排在教四楼。",
    },
    {
        "category": "library",
        "name": "西土城校区图书馆",
        "short_name": "图书馆",
        "location_hint": "校园中南部时光广场南侧，门口有标志性的 OSI 七层协议七根不锈钢立柱",
        "open_hours": "08:00-22:00",
        "items": [
            "安静自习区（靠窗带插座座位）",
            "主题研讨阅览室",
            "中外文书刊借阅区",
        ],
        "tags": "自习,读论文,安静,换环境",
        "notes": "实验室太吵或想安静啃一篇长论文/看闲书时会去图书馆靠窗位。",
    },
    {
        "category": "dorm",
        "name": "学十公寓（宿舍）",
        "short_name": "宿舍",
        "location_hint": "校园西北部宿舍区，紧邻综合食堂与运动场",
        "open_hours": "全天（楼宇门禁 23:30 刷卡）",
        "items": [
            "床铺与小书桌",
            "洗漱洗澡/吹头发",
            "睡前刷手机/看电影/听歌",
        ],
        "tags": "睡觉,午休,摸鱼,洗澡,休息",
        "notes": "回宿舍就彻底放松，晚上喜欢洗完澡窝着刷会儿抖音、看片或聊天。",
    },
    {
        "category": "sports",
        "name": "田径场 / 体育馆 / 校内游泳馆",
        "short_name": "操场/游泳馆",
        "location_hint": "校园中西部（靠近宿舍区与老食堂）",
        "open_hours": "田径场全天；体育馆/游泳馆按开放场次（常至 21:00）",
        "items": [
            "田径场夜跑 3–5 公里",
            "校内游泳馆游泳",
            "体育馆羽毛球",
        ],
        "tags": "运动,跑步,游泳,解压",
        "notes": "实验跑崩或坐久了肩颈僵硬时，晚上会去操场慢跑几圈或去游泳馆游几趟。",
    },
    {
        "category": "food_outside",
        "name": "南门外 / 明光村小吃与小馆子",
        "short_name": "明光村",
        "location_hint": "出北邮南门步行 5–8 分钟，明光村小区及周边巷子",
        "open_hours": "10:30-22:30",
        "items": [
            "川菜小馆/烤鱼",
            "江西瓦罐汤",
            "新疆烤肉与炒馕",
            "过桥米线与麻辣烫",
        ],
        "tags": "校外,聚餐,解馋,夜宵,性价比",
        "notes": "周末或发完 paper/开完大组会，偶尔跟同门或自己去明光村改善一顿。",
    },
    {
        "category": "food_outside",
        "name": "小西天 / 北太平庄老馆子片区",
        "short_name": "小西天",
        "location_hint": "学校南边步行约 15 分钟或骑共享单车 6 分钟",
        "open_hours": "11:00-22:00",
        "items": [
            "老牌京味家常菜/面馆",
            "秋冬羊蝎子火锅/烤鱼",
            "中国电影资料馆艺术影院（小西天附近，看老片/作者电影）",
        ],
        "tags": "看电影,老馆子,周末,约饭",
        "notes": "离中国电影资料馆特别近！周末遇到想看的作者电影或老片展映会顺路去小西天吃饭。",
    },
    {
        "category": "nearby",
        "name": "蓟门桥与学院路独立咖啡馆",
        "short_name": "蓟门桥咖啡馆",
        "location_hint": "西土城路沿线向南至蓟门桥一带，步行/骑车 10 分钟",
        "open_hours": "09:30-20:30",
        "items": [
            "手冲/澳白/dirty",
            "安静带插座长桌（适合带电脑读论文）",
        ],
        "tags": "咖啡,安静,周末,换心情",
        "notes": "周末不想闷在实验室也不想回宿舍躺着时，会背电脑去蓟门桥附近独立咖啡馆坐一下午。",
    },
    {
        "category": "nearby",
        "name": "西土城地铁站 & 牡丹园 / 中关村商圈",
        "short_name": "西土城站/商圈",
        "location_hint": "学校东侧西土城路，地铁 10 号线与 12 号线换乘站",
        "open_hours": "地铁 05:30-23:30",
        "items": [
            "地铁 10 号线 / 12 号线出行",
            "牡丹园凯德 Mall（逛街/买日用品/吃饭）",
            "中关村 / 五道口商圈（看展/逛书店/聚餐）",
        ],
        "tags": "地铁,逛街,看展,出行",
        "notes": "东门出去就是西土城站，去牡丹园、五道口、中关村或者进城看展都非常方便。",
    },
]

# 研二计算机/大模型安全周课表（weekday: 0=周一 .. 6=周日，节次严格对齐北邮作息表）
BUPT_COURSES: list[dict[str, Any]] = [
    {
        "kind": "course",
        "name": "人工智能安全前沿研讨",
        "weekday": 0,
        "start_time": "09:50",
        "end_time": "11:25",
        "location": "教三楼 335 教室",
        "teacher_or_note": "第3-4节，研二方向研讨课，轮流做 paper presentation",
        "importance": 4,
        "interruptibility": "low",
    },
    {
        "kind": "meeting",
        "name": "课题组每周例会（组会）",
        "weekday": 1,
        "start_time": "14:45",
        "end_time": "16:25",
        "location": "教三楼 7 层会议室",
        "teacher_or_note": "第8-9节时段，汇报本周实验进展与消融结果，基本不能看手机",
        "importance": 5,
        "interruptibility": "very_low",
    },
    {
        "kind": "course",
        "name": "高级机器学习与系统安全（旁听研讨）",
        "weekday": 2,
        "start_time": "09:50",
        "end_time": "11:25",
        "location": "教三楼 217 教室",
        "teacher_or_note": "第3-4节，偶尔听感兴趣的新专题，课间可回消息",
        "importance": 3,
        "interruptibility": "low",
    },
    {
        "kind": "routine",
        "name": "操场慢跑 / 游泳馆锻炼",
        "weekday": 2,
        "start_time": "19:30",
        "end_time": "20:30",
        "location": "田径场 / 体育馆 / 校内游泳馆",
        "teacher_or_note": "周中固定运动解压，运动时不太看手机",
        "importance": 3,
        "interruptibility": "low",
    },
    {
        "kind": "course",
        "name": "学术论文写作与科研交流",
        "weekday": 3,
        "start_time": "13:00",
        "end_time": "14:35",
        "location": "教四楼 204 教室",
        "teacher_or_note": "第6-7节，讲英文论文结构与 rebuttal 技巧",
        "importance": 3,
        "interruptibility": "low",
    },
    {
        "kind": "routine",
        "name": "实验周报整理与代码复盘",
        "weekday": 4,
        "start_time": "10:00",
        "end_time": "11:30",
        "location": "教三楼 7 层实验室",
        "teacher_or_note": "整理本周实验记录发给导师，写完就轻松了",
        "importance": 4,
        "interruptibility": "medium",
    },
    {
        "kind": "routine",
        "name": "周末慢跑或游泳",
        "weekday": 5,
        "start_time": "17:00",
        "end_time": "18:00",
        "location": "田径场 / 体育馆 / 校内游泳馆",
        "teacher_or_note": "看天气和心情，下雨就改去游泳馆或偷懒",
        "importance": 2,
        "interruptibility": "medium",
    },
]


async def apply_bupt_preset(
    db: Database,
    role_id: int,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """为指定角色导入北京邮电大学（西土城校区）真实生活档案与课表预设。

    overwrite=False 时采用幂等导入：已有基础档案/地点/课程时保留现有数据；
    overwrite=True 时清空该角色旧地点与课程后写入完整预设。
    """
    role_id = int(role_id)
    now = time.time()
    existing_profile = await db.fetchone(
        "SELECT role_id FROM role_life_profiles WHERE role_id=?",
        (role_id,),
    )
    if existing_profile is None or overwrite:
        await db.execute(
            "INSERT OR REPLACE INTO role_life_profiles("
            "role_id,school_name,campus,college,major_grade,dorm_name,lab_name,"
            "city,sleep_profile,habits_summary,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                role_id,
                BUPT_PROFILE["school_name"],
                BUPT_PROFILE["campus"],
                BUPT_PROFILE["college"],
                BUPT_PROFILE["major_grade"],
                BUPT_PROFILE["dorm_name"],
                BUPT_PROFILE["lab_name"],
                BUPT_PROFILE["city"],
                json.dumps(BUPT_PROFILE["sleep_profile"], ensure_ascii=False),
                BUPT_PROFILE["habits_summary"],
                now,
            ),
        )

    existing_places = await db.fetchall(
        "SELECT id, name FROM role_life_places WHERE role_id=?",
        (role_id,),
    )
    if overwrite and existing_places:
        await db.execute(
            "DELETE FROM role_life_places WHERE role_id=?", (role_id,)
        )
        existing_places = []

    places_inserted = 0
    if not existing_places:
        for item in BUPT_PLACES:
            await db.execute(
                "INSERT INTO role_life_places("
                "role_id,category,name,short_name,location_hint,open_hours,"
                "items,tags,notes,active,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,1,?)",
                (
                    role_id,
                    item["category"],
                    item["name"],
                    item["short_name"],
                    item["location_hint"],
                    item["open_hours"],
                    json.dumps(item["items"], ensure_ascii=False),
                    item["tags"],
                    item["notes"],
                    now,
                ),
            )
            places_inserted += 1

    existing_courses = await db.fetchall(
        "SELECT id FROM role_life_courses WHERE role_id=?",
        (role_id,),
    )
    if overwrite and existing_courses:
        await db.execute(
            "DELETE FROM role_life_courses WHERE role_id=?", (role_id,)
        )
        existing_courses = []

    courses_inserted = 0
    if not existing_courses:
        for item in BUPT_COURSES:
            await db.execute(
                "INSERT INTO role_life_courses("
                "role_id,kind,name,weekday,start_time,end_time,location,"
                "teacher_or_note,importance,interruptibility,active,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,1,?)",
                (
                    role_id,
                    item["kind"],
                    item["name"],
                    int(item["weekday"]),
                    item["start_time"],
                    item["end_time"],
                    item["location"],
                    item["teacher_or_note"],
                    int(item["importance"]),
                    item["interruptibility"],
                    now,
                ),
            )
            courses_inserted += 1

    return {
        "role_id": role_id,
        "preset": "bupt_xitucheng",
        "overwrite": overwrite,
        "places_inserted": places_inserted,
        "courses_inserted": courses_inserted,
    }
