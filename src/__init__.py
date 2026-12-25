"""
PL5 智能化排列五推理研究分析系统
源代码包
"""

__version__ = "10.4.0"

# 展示口径版本（邮件/日志/归档元数据统一用它）：由 __version__ 派生，避免两处漂移。
# 为什么单独给一个常量：邮件历史上直接回显 training_info.json 里的 model_version，
# 那是"上次训练时写入的旧值"，升级代码后若不重训，邮件仍显示旧版本。
SYSTEM_VERSION = "V" + ".".join(__version__.split(".")[:2])
