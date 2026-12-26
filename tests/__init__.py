# -*- coding: utf-8 -*-
"""单元测试包初始化：隔离真实运行日志文件。"""
import os

os.environ.setdefault("FOCUSPET_NO_FILE_LOG", "1")
