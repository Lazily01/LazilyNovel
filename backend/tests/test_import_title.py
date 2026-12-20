"""导入建章标题清洗测试：纯章号标题存空，避免编辑器「第 3 章 第三章」重复。"""
from app.routers.stories.import_novel import _clean_import_title


def test_pure_marker_cleared():
    assert _clean_import_title("第三章") == ""
    assert _clean_import_title("第3章") == ""
    assert _clean_import_title(" 第十二章 ") == ""
    assert _clean_import_title("第一百四十回") == ""
    assert _clean_import_title("Chapter 7") == ""
    assert _clean_import_title("序章") == ""
    assert _clean_import_title("") == ""


def test_titled_chapter_kept():
    assert _clean_import_title("第三章 油条西施") == "第三章 油条西施"
    assert _clean_import_title("油条西施") == "油条西施"
    assert _clean_import_title("楔子：暴风雪之夜") == "楔子：暴风雪之夜"
