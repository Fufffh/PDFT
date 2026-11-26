# 来源与修改说明

- 应用流程来源：PDFMathTranslate-next，版本 2.9.0，https://github.com/PDFMathTranslate-next/PDFMathTranslate-next 。本精简应用重写界面与服务编排，不再导入 `pdf2zh_next`。
- PDF 引擎来源：BabelDOC，版本 0.6.2，https://github.com/funstory-ai/BabelDOC 。引擎源码位于 `vendor/babeldoc`，原有文件版权与内嵌第三方许可证保留。根目录 `LICENSE` 来自该发行版本。
- 这是衍生项目，不是上游官方发行版。不附带用户的 PDF、API Key、会话日志、缓存和模型权重。

## BabelDOC 本地修改

1. `format/pdf/content_protection.py`：增加自动保护区域、完整原文行边界对齐、作者和单位保护。
2. `format/pdf/high_level.py`：在段落提取前应用保护。
3. `format/pdf/document_il/utils/layout_helper.py`：保护区域的字符归属优先。
4. `format/pdf/document_il/midend/il_translator.py`、`il_translator_llm_only.py`：页眉页脚保留规则、数值含义约束与译文完整性复查。
5. `format/pdf/translation_quality.py`：漏译检测、有限重试和数值关系纠正；0.2.0 补译核验改为按顺序比较公式占位符和样式标记。
6. `format/pdf/translation_config.py`：默认传递公式占位符含义。
7. `format/pdf/document_il/midend/typesetting.py`：修复单词宽度重复计算，并为适用的中文正文行提供有上限的两端对齐。
8. `assets/assets.py`：放宽资源下载超时，限制同时连接数。
9. 删除 `babeldoc/main.py` 通用命令行入口；精简项目不暴露多语言、双语与复杂参数。
10. 删除未被核心翻译链路引用的 `babeldoc/tools`：独立执行服务、字体元数据生成和斜体辅助开发工具。

所有修改文件的可编辑源码都包含在本项目中。未改动原电脑上的 PDFMathTranslate-next 应用文件，本目录是独立的精简副本；此前对旧工具所做的排版修复也被复制进来。
