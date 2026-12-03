"""模型插件：ModelPlugin 四接口 + Naive / StatsForecast / LightGBM 实现。"""

from backend.app.plugins.models.base import ModelPlugin
from backend.app.plugins.models.lightgbm_plugin import LightGBMPlugin
from backend.app.plugins.models.naive_plugin import NaivePlugin
from backend.app.plugins.models.statsforecast_plugin import StatsForecastPlugin

__all__ = ["LightGBMPlugin", "ModelPlugin", "NaivePlugin", "StatsForecastPlugin"]
