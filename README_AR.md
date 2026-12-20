# بصيرة · محرك معرفة واسترجاع عربي

[English](README.md) · [التشغيل](docs/OPERATIONS.md) · [واجهات المطورين](docs/API_REFERENCE.md) · [MCP](docs/MCP_INTEGRATION.md)

يتيح بصيرة لمطوري تطبيقات الذكاء الاصطناعي وRAG استرجاع النص الأصلي ومصدره ومرجعه، والتحقق بإيصال من بقاء المادة كما كانت عند البحث. يعمل محليًا دون نموذج لغوي مولّد ولا يصدر فتاوى.

تشمل النسختان **71,837 مادة** من [المصادر الموثقة](docs/DATA_SOURCES.md)، منها 6,236 آية من تنزيل و46,891 سجل حديث عبر open-hadith-data و18,710 فتوى من موقع ابن باز.

![مسار المعرفة من المصدر حتى التحقق](media/Architecture.svg)

## التشغيل السريع على Windows

استخدم PowerShell داخل المجلد مع Python 3.13 بنواة 64 بت وSQLite يدعم FTS5. ضع ملف `basira-S0.zip` المرفق في مجلد مجاور لمجلد المشروع اسمه `BASIRA_RELEASE_ASSETS`. اترك الملفات مضغوطة ليفحص المثبّت [بصماتها](assets.json). اختُبر هذا الإصدار على Windows CPU ولم يُختبر على Linux.

[تنزيل الإصدار v1.0.0](https://github.com/ziadhahim00/basira-retrieval/releases/tag/v1.0.0) · [basira-S0.zip](https://github.com/ziadhahim00/basira-retrieval/releases/download/v1.0.0/basira-S0.zip) · [basira-model.zip](https://github.com/ziadhahim00/basira-retrieval/releases/download/v1.0.0/basira-model.zip) · [basira-index.zip](https://github.com/ziadhahim00/basira-retrieval/releases/download/v1.0.0/basira-index.zip) · [basira-verification.zip](https://github.com/ziadhahim00/basira-retrieval/releases/download/v1.0.0/basira-verification.zip)

تعمل نسخة Core بمحرك Lexical للبحث اللفظي عبر BM25 والتعرف على المراجع دون نموذج تضمين.
```powershell
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
$app = "runtime/app/launch.py"
& $py -I -B install.py core ../BASIRA_RELEASE_ASSETS
& $py -I -B -X utf8 $app build --canonical canonical/S0
& $py -I -B -X utf8 $app verify
& $py -I -B -X utf8 $app search "فضل الصدقة" --top-k 5
```

لترقية التثبيت نفسه إلى Full أضف `basira-model.zip` و`basira-index.zip` إلى مجلد الحزم. يجمع Hybrid الافتراضي ترتيب البحث اللفظي والدلالي. يستخدم Semantic تضمينات E5 متعددة اللغات. يمكنك طلب `--engine lexical` صراحةً. يظهر خطأ عند نقص الموارد دون تبديل صامت.
```powershell
& $py -m pip install -r requirements/windows-cpu.txt
& $py -I -B install.py full ../BASIRA_RELEASE_ASSETS
& $py -I -B -X utf8 $app engines
& $py -I -B -X utf8 $app search "فضل الصدقة"
& $py -I -B -X utf8 $app search "فضل الصدقة" --engine semantic
```

## الواجهة والتكامل

شغّل واجهة البحث وخادم HTTP محليًا.
```powershell
& $py -I -B -X utf8 $app serve --open
```

من نافذة ثانية شغّل عميل HTTP للبحث والتحقق، ثم ولّد إعداد MCP المحلي. يعرض مثال JSON استدعاء الأداة بعد التهيئة.
```powershell
.\.venv\Scripts\python.exe -I -X utf8 runtime/app/examples/client.py
.\.venv\Scripts\python.exe -I -X utf8 runtime/app/launch.py mcp-config
```

```json
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"search_knowledge","arguments":{"query":"2:256","top_k":1}}}
```

لإضافة مصدر سجّله وعرّف نوعه عند الحاجة، ثم افحص دفعة JSONL قبل تفعيل إصدار جديد وتحديث الفهرس. راجع [دليل الإدخال وأحكام الحديث](docs/INGESTION_GUIDE.md) و[البنية](docs/ARCHITECTURE.md) و[المحركات](docs/RETRIEVAL_ENGINE.md).

## التقييم

Held-out evaluation with AI-assisted relevance judgments.

| Engine | nDCG@10 | Recall@10 | Precision@10 |
|---|---:|---:|---:|
| E0 | 0.4476 | 0.2937 | 0.3684 |
| Lexical | 0.6044 | 0.4190 | 0.5368 |
| Semantic | 0.6770 | 0.4577 | **0.6895** |
| Hybrid | **0.6969** | **0.4877** | 0.6579 |

تحسّن nDCG@10 للهجين بنحو 55.7% نسبيًا فوق E0 التاريخي. بلغ زمن P95 الداخلي 577.5 ملّي ثانية وعبر HTTP نحو 560.4 ملّي ثانية في قياسين منفصلين. بلغت ذروة الذاكرة 1.820 GB والبدء البارد 21.06 ثانية. نجح 104 من 104 اختبارات في Windows CPU.

دخل 19 من 24 استعلامًا في متوسط الترتيب. شمل التحكيم 584 زوجًا بمساعدة الذكاء الاصطناعي دون تحكيم بشري مستقل، ولم يشمل كل الأدلة خارج أول عشر نتائج. تراجع استدعاء الحديث للهجين أمام اللفظي، وقد تظهر نتائج عند غياب الدليل الكافي. راجع [التقييم](docs/EVALUATION.md) و[القيود](docs/LIMITATIONS.md). يسري [MIT](LICENSE) على الكود الذي يملك صاحب المشروع حق ترخيصه فقط. تحتفظ البيانات والنموذج والفهرس ومواد الأطراف الأخرى [بشروطها الخاصة](docs/DATA_SOURCES.md).
