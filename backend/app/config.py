"""应用配置（全部为本地虚构环境，不含任何真实支付/拍卖配置）。"""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AUCTION_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg2://ccdev:ccdev@127.0.0.1:5432/auction_dev"
    jwt_secret: str = "dev-only-insecure-secret-change-me"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 12

    # 行锁等待上限（毫秒），超时后友好失败，由调用方决定是否重试
    lock_timeout_ms: int = 30_000
    # 后台结算扫描间隔（真实毫秒）
    sweep_interval_ms: int = 500
    # 打开调试钩子（测试环境开启：崩溃注入、提交前停滞）
    debug: bool = False

    # 打包交付站：平面单层、不可旋转/堆叠；箱 100×100，每箱 10 积分，最多 2 箱、上限 20
    pack_box_width: int = 100
    pack_box_height: int = 100
    pack_price_per_box: int = 10
    pack_max_boxes: int = 2
    pack_budget: int = 20


@lru_cache
def get_settings() -> Settings:
    return Settings()
