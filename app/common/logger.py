import os
import logging
import sys
import traceback
from logging.handlers import RotatingFileHandler
from datetime import datetime

from app.common.config import cfg, LOCAL_PATH, PORTABLE


class CustomRotatingFileHandler(RotatingFileHandler):
    """
    使日志分片名称不再放到后缀中

    RotatingFileHandler: aaa.log.1
    CustomRotatingFileHandler: aaa_1.log
    """

    def doRollover(self):
        """
        Do a rollover, as described in __init__().
        """
        if self.stream:
            self.stream.close()
            self.stream = None
        if self.backupCount > 0:
            for i in range(self.backupCount - 1, 0, -1):
                sfn = self._get_new_file_name(i)
                dfn = self._get_new_file_name(i + 1)
                if os.path.exists(sfn):
                    if os.path.exists(dfn):
                        os.remove(dfn)
                    os.rename(sfn, dfn)
            dfn = self._get_new_file_name(1)
            if os.path.exists(dfn):
                os.remove(dfn)
            os.rename(self.baseFilename, dfn)
        if not self.delay:
            self.stream = self._open()

    def _get_new_file_name(self, index):
        """
        Generate a new file name with the index inserted before the extension.
        """
        base, ext = os.path.splitext(self.baseFilename)
        return f"{base}_{index}{ext}"


class Logger:
    def __init__(self, name, console_output=False):
        self.name = name
        self.logger = logging.getLogger(name)
        self.logger.setLevel(cfg.get(cfg.logLevel))

        self.logDir = self._resolve_log_dir()

        try:
            os.makedirs(self.logDir, exist_ok=True)
        except OSError:
            # 兜底：APPDATA 写不了就回当前目录，别让日志把程序启动搞挂
            self.logDir = os.path.join(os.getcwd(), 'log')
            os.makedirs(self.logDir, exist_ok=True)

        log_file = os.path.join(self.logDir, self._get_log_file())
        file_handler = CustomRotatingFileHandler(
            log_file, maxBytes=2 * 1024 * 1024, backupCount=20, encoding='utf-8')
        formatter = logging.Formatter(
            '%(asctime)s - [%(TAG)s] %(levelname)s - %(message)s')
        file_handler.setFormatter(formatter)
        self.logger.addHandler(file_handler)

        if console_output:
            console_handler = logging.StreamHandler()
            console_handler.setFormatter(formatter)
            self.logger.addHandler(console_handler)

    @staticmethod
    def _resolve_log_dir():
        """日志目录

        源码运行时是 `项目根/log`；但打成独立版后 cwd 在 `_internal` 里，
        日志会埋在那儿，测试用户反馈问题时根本找不到。所以 exe 版统一放到
        `%APPDATA%\\Seraphine\\log`，和配置文件同一个地方，一句话就能说明白。
        """
        # 绿色版（数据就在程序目录里）和曾经的单文件版都放 LOCAL_PATH\log；
        # 只有源码运行才用「当前目录/log」—— 开发时想直接看，不想去翻 APPDATA。
        if getattr(sys, 'frozen', False) or PORTABLE:
            return os.path.join(LOCAL_PATH, 'log')

        return os.path.join(os.getcwd(), 'log')

    def _get_log_file(self):
        today = datetime.now().strftime('%Y-%m-%d')
        log_file = f"{self.name}_{today}_%s.log" % logging.getLevelName(
            cfg.get(cfg.logLevel))
        return log_file

    def log(self, level, message, tag=None):
        # FIXME if tag is none an exception will be thrown
        extra = {'TAG': tag} if tag else {}
        self.logger.log(level, message, extra=extra)

    def debug(self, message, tag=None):
        self.log(logging.DEBUG, message, tag)

    def info(self, message, tag=None):
        self.log(logging.INFO, message, tag)

    def warning(self, message, tag=None):
        self.log(logging.WARNING, message, tag)

    def error(self, message, tag=None):
        self.log(logging.ERROR, message, tag)

    def exception(self, message, exce, tag=None):
        self.error(f"{message}: {self.get_traceback_string(exce)}", tag)

    def critical(self, message, tag=None):
        self.log(logging.CRITICAL, message, tag)

    def get_traceback_string(self, exception):
        # 获取异常的调用堆栈信息的字符串形式
        traceback_list = traceback.format_exception(
            type(exception), exception, exception.__traceback__)
        traceback_str = ''.join(traceback_list)
        return traceback_str


logger = Logger("Seraphine")


if __name__ == "__main__":
    # 示例：开启控制台输出
    log = Logger("Seraphine", console_output=True)

    log.debug("This is a debug message.")
    log.info("This is an info message.")
    log.warning("This is a warning message.")
    log.error("This is an error message.")
    log.critical("This is a critical message.")
