from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
import logging

from routers import detect,stats
from routers.narrative_game import router as game_router

# 日志配置
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    logger.info("🚀 鄂止骗后端服务启动中...")
    yield
    logger.info("👋 鄂止骗后端服务关闭")


app = FastAPI(
    title="鄂止骗后端",
    description="鄂尔多斯反诈小程序后端服务",
    version="2.0.0",
    lifespan=lifespan
)

# 配置跨域
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def hello():
    return {"message": "鄂止骗后端启动成功！", "version": "2.0.0"}


@app.get("/health")
def health():
    """全局健康检查"""
    return {"status": "ok"}


# 注册路由（统一管理前缀和标签）
app.include_router(detect.router, prefix="/api/detect", tags=["反诈检查"])
app.include_router(game_router, prefix="/api/game", tags=["游戏闯关"])
app.include_router(stats.router, prefix="/api", tags=["统计"])

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
