# routers/stats.py
"""
用户统计数据API
记录检测次数、游戏场次、通关率
"""

from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
import json
import os
from pathlib import Path
import logging

logger = logging.getLogger(__name__)
router = APIRouter()

# 统计数据文件路径
STATS_FILE = Path(__file__).parent.parent / "user_stats.json"


class StatsData(BaseModel):
    detect_count: int = 0  # 检测次数
    game_count: int = 0  # 游戏场次
    win_count: int = 0  # 通关次数
    win_rate: float = 0.0  # 通关率


class StatsUpdateRequest(BaseModel):
    detect_add: int = 0  # 检测次数增量
    game_add: int = 0  # 游戏场次增量
    win_add: int = 0  # 通关次数增量


def load_stats() -> StatsData:
    """加载统计数据"""
    if STATS_FILE.exists():
        try:
            with open(STATS_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return StatsData(**data)
        except Exception as e:
            logger.error(f"加载统计数据失败: {e}")
    return StatsData()


def save_stats(stats: StatsData):
    """保存统计数据"""
    try:
        with open(STATS_FILE, 'w', encoding='utf-8') as f:
            json.dump(stats.model_dump(), f, ensure_ascii=False, indent=2)
        logger.info(f"💾 统计数据已保存: 检测{stats.detect_count}次, 游戏{stats.game_count}场, 通关{stats.win_count}次")
    except Exception as e:
        logger.error(f"保存统计数据失败: {e}")


@router.get("/stats", response_model=StatsData)
def get_stats():
    """获取用户统计数据"""
    stats = load_stats()
    # 计算通关率
    if stats.game_count > 0:
        stats.win_rate = round(stats.win_count / stats.game_count * 100, 1)
    return stats


@router.post("/stats/update", response_model=StatsData)
def update_stats(request: StatsUpdateRequest):
    """更新统计数据"""
    stats = load_stats()

    stats.detect_count += request.detect_add
    stats.game_count += request.game_add
    stats.win_count += request.win_add

    # 确保数据不为负
    stats.detect_count = max(0, stats.detect_count)
    stats.game_count = max(0, stats.game_count)
    stats.win_count = max(0, min(stats.win_count, stats.game_count))

    # 计算通关率
    if stats.game_count > 0:
        stats.win_rate = round(stats.win_count / stats.game_count * 100, 1)
    else:
        stats.win_rate = 0.0

    save_stats(stats)
    return stats


@router.post("/stats/reset")
def reset_stats():
    """重置统计数据"""
    save_stats(StatsData())
    return {"status": "success", "message": "统计数据已重置"}
