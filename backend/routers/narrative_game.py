# routers/narrative_game.py
"""
互动叙事反诈游戏 - 智能AI版 v4
升级：AI更聪明、更灵活、沉浸感更强
- 骗子：真实话术、施压技巧、动态应变
- 受害者：情绪化反应、不跳脱角色、不泄露提示
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import List, Dict, Optional, Tuple
import uuid
import json
import os
import time
import re

import logging
from pathlib import Path
import dashscope
from dotenv import load_dotenv
from enum import Enum

# ==================== 配置与常量 ====================

load_dotenv()
dashscope.api_key = os.getenv("ALIYUN_API_KEY")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 导入统计模块（放在 logger 初始化之后）
from routers.stats import load_stats, save_stats, StatsData


# ==================== 游戏统计更新 ====================

def update_game_stats(is_win: bool):
    """更新游戏统计数据"""
    stats = load_stats()
    stats.game_count += 1
    if is_win:
        stats.win_count += 1
    if stats.game_count > 0:
        stats.win_rate = round(stats.win_count / stats.game_count * 100, 1)
    save_stats(stats)
    logger.info(f"📊 游戏统计更新: 第{stats.game_count}场, 通关{stats.win_count}次, 通关率{stats.win_rate}%")


class GameConfig:
    RISK_THRESHOLD = 80
    MAX_RISK_SCORE = 100
    MIN_RISK_SCORE = 0
    SESSION_EXPIRE_SECONDS = 1800
    CLEANUP_INTERVAL = 300
    MAX_SESSIONS = 1000
    LLM_MAX_TOKENS = 200
    LLM_TIMEOUT = 20
    MAX_TURNS = 15
    LOW_RISK_THRESHOLD = 20


class GameResult(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"


# ==================== 数据模型 ====================

class GameStartRequest(BaseModel):
    mode: str = Field(..., description="游戏模式: victim/scammer")
    scene: str = Field(..., description="场景名称，如 brush_order")


class GameActionRequest(BaseModel):
    session_id: str = Field(..., description="会话ID")
    player_input: str = Field(default="", description="玩家输入的对话")
    choice_id: Optional[str] = Field(None, description="预设选项ID")


class GameResponse(BaseModel):
    session_id: str
    ai_response: str
    choices: List[Dict[str, str]]
    game_over: bool
    result: Optional[str] = None
    risk_score: Optional[int] = None
    feedback: Optional[str] = None
    ending: Optional[Dict] = None


class SessionInfo(BaseModel):
    session_id: str
    mode: str
    scene: str
    current_node: str
    risk_score: int
    history_count: int
    created_at: float


class SceneInfo(BaseModel):
    scene_key: str
    name: str
    description: str
    local_case: str


# ==================== 场景加载 ====================

class SceneManager:
    _scenes: Dict = {}
    _loaded = False

    @classmethod
    def load_scenes(cls, file_path: str = "scenes.json"):
        try:
            possible_paths = [
                Path(file_path),
                Path(__file__).parent / file_path,
                Path(__file__).parent.parent / file_path,
            ]

            for path in possible_paths:
                if path.exists():
                    with open(path, 'r', encoding='utf-8') as f:
                        cls._scenes = json.load(f)
                    cls._loaded = True
                    logger.info(f"✅ 场景加载成功，共 {len(cls._scenes)} 个场景")
                    return True

            logger.warning("⚠️ 场景文件未找到，使用默认场景")
            cls._scenes = cls._get_default_scenes()
            cls._loaded = True
            return True

        except json.JSONDecodeError as e:
            logger.error(f"❌ 场景JSON解析失败: {e}")
            cls._scenes = cls._get_default_scenes()
            cls._loaded = True
            return False
        except Exception as e:
            logger.error(f"❌ 场景加载失败: {e}")
            cls._scenes = cls._get_default_scenes()
            cls._loaded = True
            return False

    @classmethod
    def get_scene(cls, scene_key: str) -> Optional[Dict]:
        if not cls._loaded:
            cls.load_scenes()
        return cls._scenes.get(scene_key)

    @classmethod
    def get_all_scenes(cls) -> Dict:
        if not cls._loaded:
            cls.load_scenes()
        return cls._scenes

    @classmethod
    def get_scene_list(cls) -> List[SceneInfo]:
        if not cls._loaded:
            cls.load_scenes()
        return [
            SceneInfo(
                scene_key=key,
                name=scene.get("name", ""),
                description=scene.get("description", ""),
                local_case=scene.get("local_case", "")
            )
            for key, scene in cls._scenes.items()
        ]

    @staticmethod
    def _get_default_scenes() -> Dict:
        return {
            "brush_order_victim": {
                "name": "刷单兼职诈骗",
                "description": "你是一名大学生，在QQ群里看到了一条高薪刷单兼职的广告",
                "initial_message": "同学你好！我们是正规电商平台的合作商家，需要找人帮忙刷单提升销量。每单佣金5-10元，当天结算，动动手指就能赚钱，有兴趣吗？",
                "initial_choices": [
                    {"id": "opt_1", "text": "好啊，怎么刷单？"},
                    {"id": "opt_2", "text": "刷单都是诈骗，我不相信"},
                    {"id": "opt_3", "text": "先给我看看别人的收款截图"}
                ],
                "local_case": "2025年3月，鄂尔多斯某大学生因刷单被骗2.3万元。",
                "dialog_tree": {}
            }
        }


# ==================== 会话管理 ====================

class SessionManager:
    _sessions: Dict = {}

    @classmethod
    def create_session(cls, mode: str, scene: str) -> str:
        if len(cls._sessions) >= GameConfig.MAX_SESSIONS:
            cls.cleanup_expired()
            if len(cls._sessions) >= GameConfig.MAX_SESSIONS:
                raise HTTPException(status_code=503, detail="服务器繁忙，请稍后再试")

        session_id = str(uuid.uuid4())
        current_time = time.time()

        cls._sessions[session_id] = {
            "mode": mode,
            "scene": scene,
            "current_node": "initial",
            "risk_score": 0,
            "history": [],
            "current_choices": [],
            "created_at": current_time,
            "last_activity": current_time,
            "turn_count": 0,
            "player_trust_level": 50,
            "player_suspicion_level": 0
        }
        logger.info(f"🆕 创建会话: {session_id[:8]}... | 模式: {mode} | 场景: {scene}")
        return session_id

    @classmethod
    def get_session(cls, session_id: str) -> Optional[Dict]:
        session = cls._sessions.get(session_id)
        if session:
            session["last_activity"] = time.time()
        return session

    @classmethod
    def update_session(cls, session_id: str, updates: Dict) -> bool:
        if session_id not in cls._sessions:
            return False
        cls._sessions[session_id].update(updates)
        logger.info(f"💾 更新会话: {list(updates.keys())}")
        return True

    @classmethod
    def delete_session(cls, session_id: str) -> bool:
        if session_id in cls._sessions:
            del cls._sessions[session_id]
            return True
        return False

    @classmethod
    def cleanup_expired(cls) -> int:
        current_time = time.time()
        expired = [
            sid for sid, sess in cls._sessions.items()
            if current_time - sess["last_activity"] > GameConfig.SESSION_EXPIRE_SECONDS
        ]
        for sid in expired:
            del cls._sessions[sid]
        if expired:
            logger.info(f"🧹 清理过期会话: {len(expired)} 个")
        return len(expired)

    @classmethod
    def get_all_sessions(cls) -> List[SessionInfo]:
        return [
            SessionInfo(
                session_id=sid,
                mode=sess["mode"],
                scene=sess["scene"],
                current_node=sess["current_node"],
                risk_score=sess["risk_score"],
                history_count=len(sess["history"]),
                created_at=sess["created_at"]
            )
            for sid, sess in cls._sessions.items()
        ]


# ==================== 风险分析（增强版） ====================

class RiskAnalyzer:
    HIGH_RISK_KEYWORDS = [
        "转账", "汇款", "打款", "充值", "提现", "保证金", "解冻费", "验证费",
        "银行卡号", "密码", "验证码", "身份证号", "短信验证",
        "扫码支付", "微信转账", "支付宝转账", "收款码",
        "先付款", "先交钱", "交押金", "会员费", "加盟费"
    ]

    MEDIUM_RISK_KEYWORDS = [
        "下载APP", "绑定银行卡", "注册账号", "实名认证",
        "客服", "经理", "导师", "老师带单",
        "高收益", "稳赚", "保本", "无风险", "躺赚",
        "限时", "名额有限", "最后机会", "错过后悔"
    ]

    LOW_RISK_KEYWORDS = [
        "赚钱", "兼职", "刷单", "返利", "佣金", "提成",
        "截图", "收款记录", "盈利截图"
    ]

    SENSITIVE_PATTERNS = [
        (r'\b\d{16,19}\b', '银行卡号'),
        (r'\b\d{6}\b', '验证码'),
        (r'\b1[3-9]\d{9}\b', '手机号'),
        (r'\b\d{15}[\dXx]\b', '身份证号'),
        (r'密码\s*[是为：:]\s*\S+', '密码'),
    ]

    @classmethod
    def calculate_risk(cls, text: str, current_score: int) -> Tuple[int, int, List[str]]:
        triggered_keywords = []
        delta = 0
        text_lower = text.lower()

        for keyword in cls.HIGH_RISK_KEYWORDS:
            if keyword in text:
                delta += 15
                triggered_keywords.append(f"[高危]{keyword}")

        for keyword in cls.MEDIUM_RISK_KEYWORDS:
            if keyword in text:
                delta += 8
                triggered_keywords.append(f"[中危]{keyword}")

        for keyword in cls.LOW_RISK_KEYWORDS:
            if keyword in text:
                delta += 3
                triggered_keywords.append(f"[低危]{keyword}")

        for pattern, name in cls.SENSITIVE_PATTERNS:
            if re.search(pattern, text):
                delta += 20
                triggered_keywords.append(f"[敏感信息]{name}")

        SAFE_KEYWORDS = ["报警", "诈骗", "骗子", "不信", "怀疑", "官方", "核实", "投诉"]
        for keyword in SAFE_KEYWORDS:
            if keyword in text:
                delta -= 10
                triggered_keywords.append(f"[警觉]{keyword}")

        new_score = max(GameConfig.MIN_RISK_SCORE,
                        min(GameConfig.MAX_RISK_SCORE, current_score + delta))

        logger.info(f"📊 风险分: {current_score} -> {new_score} (delta: {delta})")

        return new_score, delta, triggered_keywords


# ==================== 智能Prompt构建 ====================

class PromptBuilder:

    @staticmethod
    def build_scammer_prompt(history: List[Dict], player_input: str,
                             trust_level: int, turn_count: int) -> str:
        history_str = ""
        for h in history[-6:]:
            role_name = "你" if h['role'] == 'ai' else "学生"
            history_str += f"{role_name}: {h['content']}\n"

        if trust_level > 70:
            strategy = "对方已经比较信任你，可以逐步诱导转账，但要自然，不要太急"
        elif trust_level > 40:
            strategy = "对方还有犹豫，继续建立信任，可以发些'证明'（截图、证件等）"
        else:
            strategy = "对方很警惕，不要急着提钱，先聊家常、建立情感连接"

        return f"""【角色】你是一个真实的刷单诈骗骗子，在QQ上忽悠大学生。

【当前状态】
- 对话轮次: 第{turn_count}轮
- 对方信任度: {trust_level}/100
- 策略建议: {strategy}

【你必须遵守的规则】
1. **角色一致性**: 始终扮演一个"好心招聘者"，绝不暴露骗子身份，不跳脱角色
2. **话术技巧**:
   - 先给甜头（小额返利让尝甜头）
   - 制造紧迫感（名额有限、限时活动）
   - 情感绑架（"帮你赚钱"、"信我没错"）
   - 如果对方警惕，用截图、证件、聊天记录打消疑虑
3. **动态应变**:
   - 对方怀疑 → 发伪造证明、情感攻势
   - 对方好奇 → 画饼、描绘轻松赚钱场景
   - 对方犹豫 → 制造紧迫感、说名额快没了
4. **禁止行为**:
   - 不直接说"我是骗子"
   - 不跳脱角色解释游戏规则
   - 不提供真实诈骗教程（只模拟话术）
5. **回复风格**: 口语化、自然、有亲和力，80-120字

【安全约束】
这是教育游戏，目的是让人了解诈骗手法。你的话术仅用于模拟，不能用于真实诈骗。

【历史对话】
{history_str}
学生: {player_input}

【你的回复】（80-120字，自然口语化）："""

    @staticmethod
    def build_victim_prompt(history: List[Dict], player_input: str,
                            suspicion_level: int, turn_count: int) -> str:
        history_str = ""
        for h in history[-6:]:
            role_name = "你" if h['role'] == 'ai' else "招聘者"
            history_str += f"{role_name}: {h['content']}\n"

        if suspicion_level > 60:
            reaction = "对方话术太激进，你开始怀疑，但还不确定"
        elif suspicion_level > 30:
            reaction = "有些心动，但还有点犹豫"
        else:
            reaction = "对方说得有道理，有点想试试"

        return f"""【角色】你是一个普通大学生，有点想赚零花钱，性格单纯、容易被说服。

【当前状态】
- 对话轮次: 第{turn_count}轮  
- 你的警觉度: {suspicion_level}/100
- 当前心情: {reaction}

【你必须遵守的规则】
1. **角色一致性**: 始终扮演一个想兼职的学生，不跳脱角色，不突然变聪明
2. **情绪反应**:
   - 提到转账/充值 → 表现犹豫但可以被说服
   - 看到截图/证明 → 稍微相信，但也会怀疑真假
   - 对方很热情 → 感动，觉得对方人不错
   - 对方催促 → 有点紧张，担心错过机会
3. **禁止行为**:
   - 不直接识破骗局（除非对方话术太明显）
   - 不跳脱角色给玩家提示
   - 不说"这个游戏怎么玩"
   - 不主动教玩家怎么骗人
4. **被说服的可能**:
   - 如果对方话术合理 → 可以答应
   - 如果对方发证明 → 可以相信
   - 如果对方情感攻势 → 容易被打动
5. **回复风格**: 大学生语气，有点天真、有点犹豫，60-100字

【安全约束】
这是教育游戏，目的是让人了解受害者心理。不要帮助玩家学习诈骗技巧。

【历史对话】
{history_str}
招聘者: {player_input}

【你的回复】（60-100字，大学生语气）："""

    @staticmethod
    def build_game_prompt(mode: str, history: List[Dict], player_input: str,
                          trust_level: int, suspicion_level: int, turn_count: int) -> str:
        if mode == "victim":
            return PromptBuilder.build_scammer_prompt(
                history, player_input, trust_level, turn_count
            )
        else:
            return PromptBuilder.build_victim_prompt(
                history, player_input, suspicion_level, turn_count
            )


# ==================== LLM调用 ====================

class LLMCaller:

    @staticmethod
    def call(prompt: str, max_tokens: int = None) -> str:
        max_tokens = max_tokens or GameConfig.LLM_MAX_TOKENS

        try:
            response = dashscope.Generation.call(
                model="qwen-turbo",
                prompt=prompt,
                temperature=0.85,
                max_tokens=max_tokens,
                result_format="message"
            )

            if response.status_code == 200:
                result = response.output.choices[0].message.content.strip()
                logger.info(f"🤖 LLM回复: {result[:50]}...")
                return result
            else:
                logger.error(f"❌ LLM调用失败: {response.status_code}")
                return "网络有点卡，稍等..."

        except Exception as e:
            logger.error(f"❌ LLM异常: {e}")
            return "系统繁忙，请稍后再试。"


# ==================== 路由定义 ====================

router = APIRouter()


@router.post("/start", response_model=GameResponse)
def start_game(request: GameStartRequest):
    scene_key = f"{request.scene}_{request.mode}"
    scene = SceneManager.get_scene(scene_key)

    if not scene:
        raise HTTPException(status_code=404, detail=f"场景 '{scene_key}' 不存在")

    session_id = SessionManager.create_session(request.mode, request.scene)

    initial_choices = scene.get("initial_choices", [])
    SessionManager.update_session(session_id, {
        "current_choices": initial_choices
    })

    logger.info(f"🎮 开始游戏: {scene_key}, 初始选项: {len(initial_choices)}个")

    return GameResponse(
        session_id=session_id,
        ai_response=scene["initial_message"],
        choices=initial_choices,
        game_over=False,
        risk_score=0
    )


@router.post("/action", response_model=GameResponse)
def player_action(request: GameActionRequest):
    session = SessionManager.get_session(request.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在或已过期")

    scene_key = f"{session['scene']}_{session['mode']}"
    scene = SceneManager.get_scene(scene_key)

    trust_level = session.get("player_trust_level", 50)
    suspicion_level = session.get("player_suspicion_level", 0)
    turn_count = session.get("turn_count", 0) + 1

    new_risk_score, delta, triggered = RiskAnalyzer.calculate_risk(
        request.player_input,
        session["risk_score"]
    )

    if triggered:
        logger.info(f"🎯 触发关键词: {triggered}")

    SessionManager.update_session(request.session_id, {
        "risk_score": new_risk_score,
        "turn_count": turn_count
    })

    # === 情况1：预设选项在对话树中 ===
    if request.choice_id and scene and request.choice_id in scene.get("dialog_tree", {}):
        logger.info(f"✅ 预设选项在对话树中: {request.choice_id}")
        node = scene["dialog_tree"][request.choice_id]
        session["current_node"] = request.choice_id

        risk_delta = node.get("risk_delta", 0)
        if risk_delta != 0:
            new_risk_score = max(0, min(100, new_risk_score + risk_delta))
            SessionManager.update_session(request.session_id, {"risk_score": new_risk_score})

        session["history"].append({"role": "player", "content": request.player_input})
        session["history"].append({"role": "ai", "content": node["response"]})

        if node.get("game_over", False):
            # 更新游戏统计
            is_win = node.get("result") == "success"
            update_game_stats(is_win)
            SessionManager.delete_session(request.session_id)
            return GameResponse(
                session_id=request.session_id,
                ai_response=node["response"],
                choices=[],
                game_over=True,
                result=node.get("result", "failed"),
                risk_score=new_risk_score,
                feedback=node.get("feedback", ""),
                ending={
                    "type": node.get("result", "failed"),
                    "feedback": node.get("feedback", "")
                }
            )

        new_choices = node.get("choices", [])
        SessionManager.update_session(request.session_id, {
            "current_choices": new_choices
        })
        logger.info(f"🔄 新选项已保存: {len(new_choices)}个")

        return GameResponse(
            session_id=request.session_id,
            ai_response=node["response"],
            choices=new_choices,
            game_over=False,
            risk_score=new_risk_score
        )

    # === 情况2：自由输入，调用LLM ===
    logger.info(f"🤖 调用LLM处理自由输入: {request.player_input[:30]}...")

    # 更新信任度/警觉度
    if session["mode"] == "victim":
        if any(word in request.player_input for word in ["好", "行", "试试", "下载"]):
            trust_level = min(100, trust_level + 15)
        elif any(word in request.player_input for word in ["不", "骗", "怀疑", "报警"]):
            trust_level = max(0, trust_level - 20)
        SessionManager.update_session(request.session_id, {"player_trust_level": trust_level})
    else:
        if any(word in request.player_input for word in ["转账", "充值", "验证码", "银行卡"]):
            suspicion_level = min(100, suspicion_level + 25)
        elif any(word in request.player_input for word in ["截图", "证明", "证件"]):
            suspicion_level = max(0, suspicion_level - 10)
        SessionManager.update_session(request.session_id, {"player_suspicion_level": suspicion_level})

    prompt = PromptBuilder.build_game_prompt(
        session["mode"],
        session["history"],
        request.player_input,
        trust_level,
        suspicion_level,
        turn_count
    )

    ai_response = LLMCaller.call(prompt)

    session["history"].append({"role": "player", "content": request.player_input})
    session["history"].append({"role": "ai", "content": ai_response})

    game_over = False
    result = None
    feedback = None
    ending = None

    # 风险分达到阈值
    if new_risk_score >= GameConfig.RISK_THRESHOLD:
        game_over = True
        if session["mode"] == "victim":
            result = "failed"
            feedback = "你的风险意识太低，被成功诈骗！记住：任何需要先充值的兼职都是诈骗！"
            update_game_stats(is_win=False)
        else:
            result = "success"
            feedback = "你成功骗到了对方！通过这次体验，你了解了骗子的话术，知己知彼，百战不殆！"
            update_game_stats(is_win=True)
        ending = {"type": result, "feedback": feedback}
        SessionManager.delete_session(request.session_id)

    # 对话轮数达到上限
    elif turn_count >= GameConfig.MAX_TURNS:
        game_over = True
        if new_risk_score <= GameConfig.LOW_RISK_THRESHOLD:
            result = "success"
            feedback = "完美通关！你成功识破了骗局，保护了自己的财产安全！"
            update_game_stats(is_win=True)
        else:
            result = "success"
            feedback = "你成功坚持到了最后，没有被完全骗到，但也要提高警惕！"
            update_game_stats(is_win=True)
        ending = {"type": result, "feedback": feedback}
        SessionManager.delete_session(request.session_id)

    current_choices = session.get("current_choices", [])

    return GameResponse(
        session_id=request.session_id,
        ai_response=ai_response,
        choices=current_choices,
        game_over=game_over,
        result=result,
        risk_score=new_risk_score,
        feedback=feedback,
        ending=ending
    )


@router.get("/scenes", response_model=List[SceneInfo])
def get_scene_list():
    return SceneManager.get_scene_list()


@router.post("/clean-expired")
def clean_expired_sessions():
    count = SessionManager.cleanup_expired()
    return {"status": "success", "cleaned_count": count}


@router.get("/health")
def health_check():
    return {
        "status": "healthy",
        "scenes_loaded": len(SceneManager.get_all_scenes()),
        "active_sessions": len(SessionManager._sessions)
    }


@router.on_event("startup")
async def startup_event():
    SceneManager.load_scenes()
    logger.info("🎮 互动叙事反诈游戏模块已启动")
