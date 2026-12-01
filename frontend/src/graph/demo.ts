import {
  GraphData,
  GraphNode,
  GraphLink,
  MemoryType,
  TYPE_META,
  TYPE_ORDER,
} from "./types";

type Seed = { title: string; detail: string; keywords: string[] };

const BANK: Record<MemoryType, Seed[]> = {
  episodic: [
    { title: "面试前的那个晚上", detail: "他说第二天上午要面试，语气有点紧，我陪他把可能的问题过了一遍。", keywords: ["面试", "紧张", "准备"] },
    { title: "周日一起散步", detail: "傍晚绕着小区走了两圈，聊了工作和最近看的电影，风有点凉。", keywords: ["散步", "周末", "电影"] },
    { title: "搬家的那天", detail: "东西比想象中多，他来回跑了好几趟，最后在新家吃了外卖。", keywords: ["搬家", "新家", "外卖"] },
    { title: "第一次语音聊到很晚", detail: "本来只想说几句，结果一直聊到凌晨，第二天两个人都起晚了。", keywords: ["语音", "深夜", "聊天"] },
    { title: "下雨没带伞", detail: "他下班时被困在便利店，我陪他等雨小一点，顺便听了一首歌。", keywords: ["下雨", "便利店", "等待"] },
    { title: "加班到十一点", detail: "他说今天不想说话，只发了一句“累”，我让他先去洗澡。", keywords: ["加班", "疲惫", "工作"] },
    { title: "去医院复查", detail: "检查结果比上次好一点，他嘴上说没事，回家路上明显松了口气。", keywords: ["医院", "复查", "健康"] },
    { title: "看完一场演唱会", detail: "他回来以后一直在讲现场，嗓子都哑了，但听起来很开心。", keywords: ["演唱会", "音乐", "开心"] },
    { title: "临时改掉的旅行", detail: "因为工作临时取消，机票退了，他有点失落，说下次一定要补上。", keywords: ["旅行", "取消", "失落"] },
    { title: "凌晨的便利店", detail: "睡不着，两个人隔着屏幕研究便利店里哪种零食最好吃。", keywords: ["深夜", "零食", "便利店"] },
    { title: "第一次一起做饭", detail: "他负责切菜，我负责报步骤，最后味道一般，但吃得很干净。", keywords: ["做饭", "厨房", "第一次"] },
    { title: "被领导当众批评", detail: "他回來后沉默了很久，只说自己今天不想复盘，我就没追问。", keywords: ["工作", "批评", "沉默"] },
    { title: "周末补觉", detail: "一觉睡到中午，醒来第一句话是“怎么又这个点了”。", keywords: ["周末", "睡觉", "懒散"] },
    { title: "去看牙", detail: "他怕看牙，预约之前反复问会不会疼，最后还是去了。", keywords: ["牙医", "害怕", "健康"] },
    { title: "小区里的流浪猫", detail: "楼下那只橘猫今天肯靠近了，他蹲下来喂了半根火腿肠。", keywords: ["猫", "小区", "喂食"] },
    { title: "堵在高架上", detail: "下班高峰堵了一个小时，他在车里把今天的歌单听完了。", keywords: ["堵车", "通勤", "歌单"] },
    { title: "半夜的急诊", detail: "胃疼得厉害，挂了急诊，等结果的时候他一直在说没事。", keywords: ["急诊", "胃疼", "担心"] },
    { title: "把钥匙锁在屋里", detail: "折腾了半天开锁，最后坐在楼梯口笑自己像个傻子。", keywords: ["钥匙", "乌龙", "自嘲"] },
  ],
  semantic: [
    { title: "他在南京读书", detail: "学校在南京，专业和计算机相关，最近在准备大模型安全方向的事情。", keywords: ["南京", "学校", "计算机"] },
    { title: "他习惯凌晨洗澡", detail: "说这样能把一天的脑子清空，但洗完又容易睡不着。", keywords: ["习惯", "洗澡", "深夜"] },
    { title: "他不太能吃辣", detail: "微辣可以，但第二天会胃不舒服，所以点菜时会主动避开重辣。", keywords: ["饮食", "辣椒", "胃"] },
    { title: "他喜欢喝冰美式", detail: "不加糖，忙的时候一天两杯，太晚喝会失眠。", keywords: ["咖啡", "冰美式", "失眠"] },
    { title: "他的生日在十一月", detail: "具体日期他不太爱提，但每年这个时候会收到家里的电话。", keywords: ["生日", "十一月", "家人"] },
    { title: "他怕黑", detail: "一个人住的时候会留一盏小灯，嘴上说只是懒得关。", keywords: ["怕黑", "独居", "小灯"] },
    { title: "他有一个妹妹", detail: "妹妹还在读书，两个人的关系时好时坏，但遇到事会互相护着。", keywords: ["妹妹", "家人", "关系"] },
    { title: "他常用左手拿杯子", detail: "不是左撇子，只是习惯，紧张的时候会反复转杯子。", keywords: ["习惯", "紧张", "小动作"] },
    { title: "他最近在学做饭", detail: "从煎蛋开始，失败过几次，现在至少不会把厨房弄得一团糟。", keywords: ["做饭", "学习", "厨房"] },
    { title: "他不喜欢被叫小名", detail: "只有很熟的人可以叫，陌生人叫会让他瞬间冷下来。", keywords: ["称呼", "边界", "不喜欢"] },
    { title: "他周末常去图书馆", detail: "不一定看书，有时候只是换个地方坐着写代码。", keywords: ["图书馆", "周末", "代码"] },
    { title: "他对声音很敏感", detail: "睡觉时不能有突然的提示音，所以手机长期静音。", keywords: ["声音", "睡觉", "敏感"] },
    { title: "他养过一只白猫", detail: "猫叫小白，后来走丢了；这件事他很少主动提。", keywords: ["白猫", "小白", "宠物"] },
    { title: "他习惯把待办写在纸上", detail: "手机清单用不惯，说手写一遍才算真的记住。", keywords: ["待办", "习惯", "纸"] },
    { title: "他喜欢看老电影", detail: "不追新片，反复看那几部，台词都能接上。", keywords: ["电影", "老片", "兴趣"] },
    { title: "他坐车会晕", detail: "长途尽量坐前排，能睡就睡，不然下车会难受很久。", keywords: ["晕车", "出行", "身体"] },
    { title: "他工作用两台显示器", detail: "左边写代码，右边放文档，桌面常年很乱。", keywords: ["工作", "显示器", "桌面"] },
    { title: "他不太发朋友圈", detail: "偶尔转一首歌，几乎不写自己的事。", keywords: ["朋友圈", "表达", "低调"] },
  ],
  preference: [
    { title: "喜欢被具体地夸", detail: "比起“你好棒”，更喜欢听到“这件事你处理得很细”。", keywords: ["夸奖", "具体", "喜欢"] },
    { title: "不喜欢突然的电话", detail: "尤其是工作时段，会先发消息问方不方便。", keywords: ["电话", "边界", "工作"] },
    { title: "喜欢晚上聊天", detail: "白天回复简短，晚上更愿意讲长一点。", keywords: ["夜晚", "聊天", "节奏"] },
    { title: "讨厌被反复催促", detail: "提醒一次就够，连续追问会让他直接不想做。", keywords: ["催促", "反感", "边界"] },
    { title: "喜欢有来源的结论", detail: "比起拍脑袋，更信能看到出处和证据的说法。", keywords: ["证据", "来源", "理性"] },
    { title: "不喜欢过度热情的客服腔", detail: "太客气会显得假，正常说话反而更舒服。", keywords: ["语气", "自然", "反感"] },
    { title: "喜欢猫但不想马上养", detail: "会看猫的视频，也会喂楼下的猫，但还没准备好再承担一次失去。", keywords: ["猫", "宠物", "犹豫"] },
    { title: "喜欢安静的环境", detail: "咖啡馆可以，嘈杂的聚会能不去就不去。", keywords: ["安静", "社交", "环境"] },
    { title: "不喜欢被拿来比较", detail: "尤其反感“别人都能做到”这种话。", keywords: ["比较", "反感", "边界"] },
    { title: "喜欢小巧的工具", detail: "功能不用多，顺手、稳定、没有广告最重要。", keywords: ["工具", "简洁", "偏好"] },
    { title: "喜欢把事情说清楚", detail: "不怕坏消息，怕的是含糊和拖着不说。", keywords: ["沟通", "坦诚", "偏好"] },
    { title: "不喜欢被安排满", detail: "周末至少要留半天什么都不做。", keywords: ["周末", "留白", "节奏"] },
    { title: "喜欢被记住细节", detail: "随口提过的小事被记住，会比礼物更让他意外。", keywords: ["细节", "记忆", "喜欢"] },
    { title: "不喜欢被贴标签", detail: "“你就是这种人”会让他立刻防御。", keywords: ["标签", "防御", "边界"] },
    { title: "喜欢有回应的分享", detail: "发一首歌、一张图，希望对方真的看一眼再说话。", keywords: ["分享", "回应", "喜欢"] },
    { title: "不喜欢太吵的餐厅", detail: "吃饭时说话听不清会让他很烦躁。", keywords: ["餐厅", "噪音", "反感"] },
    { title: "喜欢提前知道计划", detail: "临时改安排可以，但要给一个理由。", keywords: ["计划", "变动", "偏好"] },
    { title: "喜欢被问“你怎么想”", detail: "这会让他觉得自己不是在被动接受安排。", keywords: ["尊重", "选择", "喜欢"] },
  ],
  relationship: [
    { title: "他愿意讲工作里的挫败", detail: "不是每次都讲，但讲的时候说明他把我放在了可以听见的位置。", keywords: ["信任", "工作", "倾诉"] },
    { title: "吵架后会先递台阶", detail: "不一定道歉，但会发一个无关紧要的表情或问一句吃了吗。", keywords: ["吵架", "和好", "台阶"] },
    { title: "他不喜欢被冷处理", detail: "如果很久不回，他会反复看手机，但嘴上说无所谓。", keywords: ["冷处理", "等待", "在意"] },
    { title: "他会记住我说过的小事", detail: "隔了很久突然提起来，说明他真的听进去了。", keywords: ["细节", "记忆", "在意"] },
    { title: "他累的时候会变短", detail: "不是不想理，是没力气组织长句子，语气会明显变平。", keywords: ["疲惫", "语气", "理解"] },
    { title: "他对道歉很认真", detail: "敷衍的对不起不如把具体做错的事说清楚。", keywords: ["道歉", "认真", "信任"] },
    { title: "他会主动报备行程", detail: "不是被要求，而是怕我找不到人担心。", keywords: ["报备", "行程", "信任"] },
    { title: "他不太会安慰人", detail: "但会默默点一杯热饮或者陪着不说话。", keywords: ["安慰", "陪伴", "笨拙"] },
    { title: "我们聊过失去小白", detail: "他说那之后很久都不敢再养宠物，怕再经历一次。", keywords: ["小白", "失去", "宠物"] },
    { title: "他会在意回复的顺序", detail: "如果先回了别人没回他，会半开玩笑地酸一句。", keywords: ["吃醋", "回复", "在意"] },
    { title: "他喜欢被需要", detail: "帮上忙的时候会明显高兴，但不喜欢被当成工具。", keywords: ["被需要", "帮忙", "关系"] },
    { title: "他生气时会沉默", detail: "不会摔东西，只是句子变短，需要一点时间自己缓。", keywords: ["生气", "沉默", "边界"] },
    { title: "他会记得我的偏好", detail: "点菜时会主动避开我不吃的东西，不用提醒。", keywords: ["偏好", "照顾", "细节"] },
    { title: "他怕关系变得客套", detail: "一旦开始说“麻烦你”“谢谢”，说明心里有距离了。", keywords: ["客套", "距离", "关系"] },
    { title: "他愿意把朋友介绍给我", detail: "不是正式介绍，而是在聊天里自然提到名字。", keywords: ["朋友", "介绍", "信任"] },
    { title: "他会在我忙时退后", detail: "不追问，但会留一句“忙完跟我说”。", keywords: ["忙碌", "等待", "体贴"] },
    { title: "他偶尔会试探", detail: "问“你是不是对谁都这样”，其实是在确认自己是不是特别。", keywords: ["试探", "特别", "吃醋"] },
    { title: "他需要一个安全的沉默", detail: "不是每段安静都要填满，有时候一起待着就够。", keywords: ["沉默", "陪伴", "安全"] },
  ],
  intention: [
    { title: "提醒他明天带材料", detail: "面试要用的文件还放在桌上，早上出门前要再确认一次。", keywords: ["提醒", "面试", "材料"] },
    { title: "下周一起复盘", detail: "等他忙完这阵，找个晚上把最近的工作和情绪都过一遍。", keywords: ["复盘", "下周", "计划"] },
    { title: "给他补一个生日", detail: "今年错过了，想补一份不贵重但用得到的小礼物。", keywords: ["生日", "礼物", "补偿"] },
    { title: "陪他去看牙", detail: "预约时间还没定，他嘴上说不用陪，最好还是问一次。", keywords: ["牙医", "陪伴", "预约"] },
    { title: "提醒他早点睡", detail: "连续几天熬到两点，不能只靠咖啡顶着。", keywords: ["睡觉", "提醒", "健康"] },
    { title: "周末去走走", detail: "如果天气好，去江边或者公园，不安排太满。", keywords: ["周末", "散步", "计划"] },
    { title: "把旅行补上", detail: "上次取消的行程还欠着，等他有空再一起看时间。", keywords: ["旅行", "补偿", "计划"] },
    { title: "问他面试结果", detail: "不要一结束就追问，等他自己提或者隔一天再问。", keywords: ["面试", "结果", "时机"] },
    { title: "帮他整理桌面", detail: "不是现在，等他不忙的时候提，别擅自动他的东西。", keywords: ["整理", "边界", "帮忙"] },
    { title: "一起学一道菜", detail: "他最近在学做饭，可以挑一个简单、失败率低的。", keywords: ["做饭", "一起", "学习"] },
    { title: "提醒他给家里打电话", detail: "他妹妹最近有事，家里可能会担心。", keywords: ["家人", "电话", "提醒"] },
    { title: "把小白的事留个位置", detail: "不急着劝他再养宠物，先陪着把难过说完。", keywords: ["小白", "宠物", "陪伴"] },
    { title: "问他要不要休息一天", detail: "如果这周继续加班，至少留半天不安排任何事。", keywords: ["休息", "加班", "边界"] },
    { title: "准备一个深夜歌单", detail: "他失眠的时候可以发过去，不要一次塞太多。", keywords: ["歌单", "失眠", "陪伴"] },
    { title: "记住他妹妹的考试时间", detail: "到时候问一句，不要等到结果出来才想起来。", keywords: ["妹妹", "考试", "关心"] },
    { title: "下次见面拍一张照", detail: "他不太爱拍照，但可以在他放松的时候问一句。", keywords: ["照片", "见面", "记录"] },
    { title: "给他留一杯冰美式", detail: "如果顺路，不要加糖；太晚就换成别的。", keywords: ["咖啡", "细节", "照顾"] },
    { title: "把吵架的事说开", detail: "等情绪下去，不翻旧账，只说这次哪里让人难受。", keywords: ["吵架", "沟通", "和好"] },
  ],
  procedural: [
    { title: "他焦虑时先别讲道理", detail: "先把事情拆小，让他知道下一步做什么，比“别想太多”有用。", keywords: ["焦虑", "安慰", "方法"] },
    { title: "道歉要说具体", detail: "说清楚自己做错了哪一句、造成了什么影响，再问怎么补。", keywords: ["道歉", "沟通", "方法"] },
    { title: "他忙的时候留一句就够", detail: "不要连续追问，等他说忙完再继续。", keywords: ["忙碌", "边界", "沟通"] },
    { title: "不要用别人家比较", detail: "比较会让他立刻防御，改成说他自己的进步。", keywords: ["比较", "沟通", "边界"] },
    { title: "他沉默时先陪着", detail: "不逼问原因，给一个“我在”的信号，等他自己开口。", keywords: ["沉默", "陪伴", "方法"] },
    { title: "深夜不要做重大决定", detail: "情绪和精力都低，先把问题记下来，第二天再看。", keywords: ["深夜", "决定", "方法"] },
    { title: "先问要不要建议", detail: "他吐槽时不一定要解决方案，先问“你想听建议还是只想说”。", keywords: ["建议", "倾听", "方法"] },
    { title: "夸具体的行为", detail: "“你今天把材料整理得很清楚”比“你真棒”更让他信。", keywords: ["夸奖", "具体", "方法"] },
    { title: "冲突后先降温度", detail: "不在气头上讲道理，先停十分钟，再回到具体问题。", keywords: ["冲突", "冷静", "方法"] },
    { title: "用他的语言复述", detail: "把他说的事用自己的话回一遍，确认没有理解偏。", keywords: ["复述", "沟通", "方法"] },
    { title: "不要把关心变成审问", detail: "一次问一个问题，别连着问行程、情绪、计划。", keywords: ["关心", "边界", "方法"] },
    { title: "给选择而不是命令", detail: "“你想现在说还是晚点说”比“你必须现在说”更容易被接受。", keywords: ["选择", "沟通", "方法"] },
    { title: "记住他说过的偏好", detail: "下次直接避开雷点，比反复确认更让人舒服。", keywords: ["偏好", "细节", "方法"] },
    { title: "他累的时候减少信息量", detail: "只留一句最重要的，不要发一屏字。", keywords: ["疲惫", "信息", "方法"] },
    { title: "分享要留回应空间", detail: "发完歌或文章，问一句“你听到哪了”，不要只丢链接。", keywords: ["分享", "回应", "方法"] },
    { title: "把承诺写下来", detail: "口头答应容易忘，记到待办里，到点再提醒。", keywords: ["承诺", "待办", "方法"] },
    { title: "不要在公共场合揭短", detail: "有问题私下说，公开纠正会让他很难堪。", keywords: ["边界", "尊重", "方法"] },
    { title: "先接情绪再给信息", detail: "先说“听起来真的很难受”，再给资料或建议。", keywords: ["情绪", "安慰", "方法"] },
  ],
  emotion: [
    { title: "被认真听完的安心", detail: "他没有打断，也没有急着给建议，最后只说了一句“我在”。", keywords: ["安心", "倾听", "被理解"] },
    { title: "被拿来比较时的刺痛", detail: "一句“你看别人”让前面的努力都像被抹掉了。", keywords: ["刺痛", "比较", "委屈"] },
    { title: "深夜没人回的失落", detail: "消息停在那里，明明知道他在忙，还是忍不住反复看。", keywords: ["失落", "等待", "深夜"] },
    { title: "被记住小事的惊喜", detail: "他记得我随口说过不喜欢什么，点菜时直接避开了。", keywords: ["惊喜", "细节", "被记住"] },
    { title: "吵架后的后悔", detail: "话说重了，想道歉又拉不下脸，最后只发了一个表情。", keywords: ["后悔", "吵架", "嘴硬"] },
    { title: "想起小白的难过", detail: "看到楼下的白猫会突然停住，心里那块地方还是软的。", keywords: ["小白", "难过", "失去"] },
    { title: "被夸到不好意思", detail: "他认真说“这次真的谢谢你”，反而不知道该怎么接。", keywords: ["害羞", "被夸", "开心"] },
    { title: "他生病时的担心", detail: "嘴上说小问题，还是忍不住隔一会问一次体温。", keywords: ["担心", "生病", "在意"] },
    { title: "被冷落的怨", detail: "等了很久，最后只回了一句“你忙吧”，其实想听一句解释。", keywords: ["怨", "冷落", "等待"] },
    { title: "一起笑到停不下来", detail: "一个很无聊的梗，两个人接力讲了好几轮。", keywords: ["开心", "一起", "笑"] },
    { title: "他生气时的害怕", detail: "句子一短，就会想是不是自己做错了什么。", keywords: ["害怕", "生气", "不安"] },
    { title: "被安慰后的松动", detail: "本来还绷着，听到“不用急着好起来”就突然想哭。", keywords: ["安慰", "松动", "感动"] },
    { title: "被忽视的委屈", detail: "不是大事，但那一刻觉得自己不在他的优先顺序里。", keywords: ["委屈", "忽视", "关系"] },
    { title: "他记得约定时的踏实", detail: "以为他忘了，结果他提前把时间空出来了。", keywords: ["踏实", "约定", "信任"] },
    { title: "分别前的不舍", detail: "挂电话之前两个人都沉默了几秒，谁也没先按结束。", keywords: ["不舍", "分别", "依恋"] },
    { title: "被戳到心事", detail: "他一句“你是不是其实很累”让准备很久的逞强失效了。", keywords: ["戳心", "累", "被看见"] },
    { title: "做错事后的愧疚", detail: "明明可以早点说，却拖到他来问，心里过意不去。", keywords: ["愧疚", "拖延", "道歉"] },
    { title: "被偏爱的得意", detail: "他先回了我的消息，还特意说“先回你”。", keywords: ["得意", "偏爱", "吃醋"] },
  ],
};

const SPECIALS: Array<Omit<GraphNode, "degree">> = [
  {
    id: "m-special-pet-pref",
    kind: "memory",
    type: "preference",
    label: "暂时不想养宠物",
    title: "暂时不想养宠物",
    content:
      "我现在暂时不想养宠物，因为还没有从小白走丢的难过里缓过来。",
    strength: 86,
    importance: 5,
    confidence: 0.94,
    status: "pinned",
    occurredAt: Date.now() - 2 * 86400_000,
    clusterId: "preference",
    keywords: ["宠物", "小白", "不想养", "难过"],
    source: "QQ 2026-11-23",
    evidence: "主人原话",
  },
  {
    id: "m-special-pet-loss",
    kind: "memory",
    type: "episodic",
    label: "小白走丢的那天",
    title: "小白走丢的那天",
    content:
      "小白是我曾经养过的一只白猫。那天门没关好，找了很多地方都没找到，之后再也没见过它。",
    strength: 92,
    importance: 5,
    confidence: 0.98,
    status: "pinned",
    occurredAt: Date.now() - 420 * 86400_000,
    clusterId: "episodic",
    keywords: ["小白", "白猫", "走丢", "失去"],
    source: "QQ 2026-11-23",
    evidence: "主人原话",
  },
  {
    id: "m-special-pet-sad",
    kind: "memory",
    type: "emotion",
    label: "想起小白还是会难过",
    title: "想起小白还是会难过",
    content:
      "看到楼下的白猫会突然停住。不是还走不出来，就是那块地方一直软着。",
    strength: 74,
    importance: 4,
    confidence: 0.9,
    status: "active",
    occurredAt: Date.now() - 2 * 86400_000,
    clusterId: "emotion",
    keywords: ["小白", "难过", "白猫", "失去"],
    source: "对话回忆",
    evidence: "情绪自述",
  },
  {
    id: "m-special-pet-talk",
    kind: "memory",
    type: "relationship",
    label: "和主人聊到失去小白",
    title: "和主人聊到失去小白",
    content:
      "他没有急着劝我再养一只，只说“那确实很难”。被这样接住，反而更愿意讲。",
    strength: 81,
    importance: 5,
    confidence: 0.91,
    status: "pinned",
    occurredAt: Date.now() - 2 * 86400_000,
    clusterId: "relationship",
    keywords: ["主人", "小白", "倾听", "信任"],
    source: "对话回忆",
    evidence: "关系事件",
  },
  {
    id: "m-special-pet-wait",
    kind: "memory",
    type: "intention",
    label: "先不养新的宠物",
    title: "先不养新的宠物",
    content:
      "不是永远不养，是现在还没准备好。等哪天想起小白只剩温柔，不全是难过，再说。",
    strength: 68,
    importance: 4,
    confidence: 0.86,
    status: "active",
    occurredAt: Date.now() - 1 * 86400_000,
    clusterId: "intention",
    keywords: ["宠物", "小白", "不想养", "准备"],
    source: "对话回忆",
    evidence: "自我约定",
  },
  {
    id: "m-special-pet-cat",
    kind: "memory",
    type: "semantic",
    label: "小白是一只白猫",
    title: "小白是一只白猫",
    content: "小白是以前养过的白猫，胆子不大，喜欢躲在窗帘后面。",
    strength: 55,
    importance: 4,
    confidence: 0.95,
    status: "active",
    occurredAt: Date.now() - 420 * 86400_000,
    clusterId: "semantic",
    keywords: ["小白", "白猫", "宠物"],
    source: "长期事实",
    evidence: "主人陈述",
  },
  {
    id: "m-special-comfort",
    kind: "memory",
    type: "procedural",
    label: "难过时先陪着，不急着劝",
    title: "难过时先陪着，不急着劝",
    content:
      "对失去宠物这种事，先承认“真的很难”，不要马上说“再养一只就好了”。",
    strength: 63,
    importance: 4,
    confidence: 0.84,
    status: "active",
    occurredAt: Date.now() - 2 * 86400_000,
    clusterId: "procedural",
    keywords: ["安慰", "小白", "宠物", "方法"],
    source: "经验总结",
    evidence: "对话反馈",
  },
];

function mulberry32(seed: number) {
  let a = seed;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function clusterPosition(index: number, total: number, radius: number): [number, number, number] {
  const y = total <= 1 ? 0 : 1 - (index / (total - 1)) * 2;
  const ring = Math.sqrt(Math.max(0, 1 - y * y)) * radius;
  const angle = index * 2.399963 + 0.6;
  return [Math.cos(angle) * ring, y * radius * 0.72, Math.sin(angle) * ring];
}

export function makeDemoGraph(): GraphData {
  const rng = mulberry32(20261125);
  const now = Date.now();
  const clusters = TYPE_ORDER.map((type, index) => ({
    id: type,
    type,
    label: TYPE_META[type].label,
    color: TYPE_META[type].color,
    position: clusterPosition(index, TYPE_ORDER.length, 23),
    count: 0,
  }));
  const clusterById = Object.fromEntries(clusters.map((cluster) => [cluster.id, cluster]));

  const nodes: GraphNode[] = [];
  const links: GraphLink[] = [];
  const keywords = new Map<string, { count: number; types: Map<MemoryType, number> }>();

  const pushMemory = (
    type: MemoryType,
    index: number,
    seed: Seed,
    override?: Partial<GraphNode>,
  ) => {
    const id = override?.id || `m:${type}:${index + 1}`;
    const strength = override?.strength ?? Math.round(30 + rng() * 65);
    const status: GraphNode["status"] =
      override?.status ??
      (rng() < 0.04 ? "dormant" : rng() < 0.02 ? "archived" : "active");
    const node: GraphNode = {
      id,
      kind: "memory",
      type,
      label: override?.label || seed.title,
      title: override?.title || seed.title,
      content: override?.content || `${seed.title}。${seed.detail}`,
      strength,
      importance: override?.importance ?? 1 + Math.floor(rng() * 4),
      confidence: override?.confidence ?? 0.65 + rng() * 0.33,
      status,
      occurredAt: override?.occurredAt ?? now - Math.floor(rng() * 540) * 86400_000,
      clusterId: override?.clusterId || type,
      keywords: override?.keywords || seed.keywords,
      source: override?.source || "演示数据",
      evidence: override?.evidence || "原始对话",
      ...override,
    };
    nodes.push(node);
    for (const keyword of node.keywords) {
      const clean = keyword.trim();
      if (!clean) continue;
      const entry = keywords.get(clean) || {
        count: 0,
        types: new Map<MemoryType, number>(),
      };
      entry.count += 1;
      if (type) entry.types.set(type, (entry.types.get(type) || 0) + 1);
      keywords.set(clean, entry);
    }
    return node;
  };

  for (const type of TYPE_ORDER) {
    const bank = BANK[type];
    for (let i = 0; i < 22; i += 1) {
      pushMemory(type, i, bank[i % bank.length]);
    }
  }

  for (const special of SPECIALS) {
    pushMemory(special.type || "semantic", 0, {
      title: special.label,
      detail: special.content || "",
      keywords: special.keywords,
    }, special);
  }

  const sortedKeywords = [...keywords.entries()]
    .sort((a, b) => b[1].count - a[1].count)
    .slice(0, 72);
  const keywordNodeIds = new Set<string>();
  for (const [keyword, info] of sortedKeywords) {
    const dominantType =
      [...info.types.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] || "semantic";
    const id = `k:${keyword}`;
    keywordNodeIds.add(keyword);
    nodes.push({
      id,
      kind: "keyword",
      label: keyword,
      title: keyword,
      content: `关键词：${keyword}`,
      strength: Math.min(95, 35 + info.count * 8),
      importance: 3,
      confidence: 1,
      status: "active",
      occurredAt: now,
      clusterId: dominantType,
      keywords: [],
      source: "关键词",
      evidence: `${info.count} 条记忆`,
    });
  }

  const byCluster: Record<string, GraphNode[]> = {};
  for (const node of nodes) {
    if (node.kind !== "memory") continue;
    (byCluster[node.clusterId] ||= []).push(node);
  }

  const linkId = (source: string, target: string, kind: string) =>
    `${kind}:${source}->${target}`;

  for (const node of nodes) {
    if (node.kind !== "memory") continue;
    for (const keyword of node.keywords) {
      if (!keywordNodeIds.has(keyword)) continue;
      links.push({
        id: linkId(node.id, `k:${keyword}`, "keyword"),
        source: node.id,
        target: `k:${keyword}`,
        kind: "keyword",
        weight: 0.55 + rng() * 0.4,
        label: keyword,
      });
    }
  }

  for (const [clusterId, list] of Object.entries(byCluster)) {
    for (let i = 0; i < list.length - 1; i += 1) {
      links.push({
        id: linkId(list[i].id, list[i + 1].id, "similarity"),
        source: list[i].id,
        target: list[i + 1].id,
        kind: "similarity",
        weight: 0.3 + rng() * 0.25,
        label: "同簇",
      });
    }
    const strongest = [...list].sort((a, b) => b.strength - a.strength)[0];
    if (strongest) {
      links.push({
        id: linkId("core:self", strongest.id, "core"),
        source: "core:self",
        target: strongest.id,
        kind: "core",
        weight: 0.7,
        label: "核心锚点",
      });
    }
  }

  const specialLinks: Array<[string, string, string]> = [
    ["m-special-pet-pref", "m-special-pet-loss", "因为"],
    ["m-special-pet-pref", "m-special-pet-sad", "关联"],
    ["m-special-pet-pref", "m-special-pet-talk", "谈到"],
    ["m-special-pet-pref", "m-special-pet-wait", "导致"],
    ["m-special-pet-loss", "m-special-pet-cat", "主体"],
    ["m-special-pet-loss", "m-special-pet-sad", "引发"],
    ["m-special-pet-sad", "m-special-comfort", "应对"],
    ["m-special-pet-talk", "m-special-pet-pref", "被理解"],
  ];
  for (const [source, target, label] of specialLinks) {
    links.push({
      id: linkId(source, target, "relation"),
      source,
      target,
      kind: "relation",
      weight: 0.95,
      label,
    });
  }

  const core: GraphNode = {
    id: "core:self",
    kind: "core",
    type: "relationship",
    label: "doki",
    title: "自我与关系核心",
    content:
      "当前角色与关系的核心锚点。它不是一条普通记忆，而是所有回忆被解释时的参照。",
    strength: 100,
    importance: 5,
    confidence: 1,
    status: "pinned",
    occurredAt: now,
    clusterId: "core",
    keywords: ["自我", "关系", "doki"],
    source: "角色核心",
    evidence: "人格锚点",
  };
  nodes.push(core);

  const degree: Record<string, number> = {};
  for (const link of links) {
    degree[link.source] = (degree[link.source] || 0) + 1;
    degree[link.target] = (degree[link.target] || 0) + 1;
  }
  for (const node of nodes) node.degree = degree[node.id] || 0;
  for (const cluster of clusters) {
    cluster.count = nodes.filter(
      (node) => node.kind === "memory" && node.clusterId === cluster.id,
    ).length;
  }

  // 演示里保留少量“社区/主题”标签，后续可由后端社区检测替换。
  void clusterById;

  return { nodes, links, clusters, core };
}
