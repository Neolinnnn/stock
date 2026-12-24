"""
Gemini 文字生成模組
負責所有 TEXT 輸出任務，Claude 不直接生成報告文字
"""
import base64
import os
import json
import time
import urllib.request
import urllib.error
from typing import Any

GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
# gemini-2.5-flash 自 2026-12-01 起由 Google 自動改導至此模型，直接寫明以免再默默換掉
DEFAULT_MODEL = "gemini-3.5-flash-lite"

# Groq：OpenAI 相容格式，作為 Gemini 配額耗盡時的備援
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
# Groq 的模型上下架頻繁，預設值僅供起步，正式使用前請以
# GET https://api.groq.com/openai/v1/models 確認當下可用者，並以環境變數覆寫
GROQ_DEFAULT_MODEL = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")

# 這些 task 只能根據附件（公司公告的 PDF）作答：沒有附件一律拒絕，也不退回 Groq
# （讀不到附件，只會拿訓練截止前的舊資料編出看似合理的數字）。
DOCUMENT_TASKS = {"product_mix", "product_mix_check", "fundamental_homework"}

PROMPTS = {
    "daily_summary": """你是台股分析師，根據以下族群掃描資料，撰寫今日市場摘要（繁體中文，300字內）：
{data}
日期：{date}
{extra}""",

    "weekly_report": """你是台股分析師，根據以下一週掃描資料，撰寫週評（繁體中文，120字內）：
{data}
週期：{date}
{extra}""",

    "stock_analysis": """你是台股分析師，根據以下個股資料，撰寫深度分析（繁體中文，400字內）：
{data}
{extra}""",

    "market_narrative": """你是台股分析師，根據以下大盤資料，撰寫今日市場敘述（繁體中文，200字內）：
{data}
日期：{date}
{extra}""",

    "product_mix": """你是台股產業分析師。附件是「{data}」自己公告的文件（{extra}）。
請只根據附件整理這家公司的產銷組合，不可使用附件以外的知識。今天是 {date}。

tables_found：先逐頁列出附件裡所有「占營收比重」的圖表與單一數字（如「AI Revenue Contribution 80%」），
  寫明頁碼、標題與分類方式，再從中挑選。
product：各產品線占「公司合併總營收」的比重表。
- 分類方式依序優先：產品別 > 應用別 > 事業部門別 > 服務別 > 技術別。製程別（奈米）不是產品組合，不可選。
  前面的分類只要有一張，就不可改用後面的分類。只取一張表，不可混用不同表。
- 表上必須直接印出百分比；只印金額、要自己換算的表不可選。
- 期間取最新的單一季；沒有單季才取最新的累計或年度。去年同期、上一季的數字不要。
- 分母必須是公司合併總營收。只算某個事業或某項產品內部的細分，of_total_revenue 填 false。
- share 逐字照抄印在上面的百分比（如 "74.7%"），公司只給區間就照抄區間（如 "25-30%"）。
  不可自行計算、估計、四捨五入，也不可從圖形長短推測；沒有印出數字的類別與合計列不要列。
- 同一張表有中英文兩頁時取中文頁。
- yoy 照抄該類別的營收年增率；沒有印出就填 null，不可拿季增率代替。
- 沒有完整的表，但明確印出某類產品占公司總營收過半（如「AI 營收貢獻 80%」），就只列那一項，其餘不要補。
- 兩者都沒有就整個填 null。
region：各地區占合併總營收的比重表，規則相同；沒有就填 null。
customers：附件明確說是這家公司客戶的名稱；供應鏈示意圖、終端品牌舉例、匿名代號（如 A 公司）都不算，沒有就空陣列。
biz_model、moat、summary：依附件內容用自己的話描述業務本身，不要寫營收、獲利或任何數字；附件沒提到就填空字串。

請嚴格以 JSON 格式回覆（不含 markdown code block，直接輸出純 JSON）：
{{
  "tables_found": ["第 6 頁 營收應用分布（應用別）"],
  "product": {{
    "page": 該表在附件的第幾頁（整份 PDF 從 1 起算，不是頁尾印的頁碼）,
    "title": "該表標題",
    "period": "資料期間，如 2026Q3、2026前三季、2025年",
    "of_total_revenue": true 或 false,
    "lines": [
      {{"name": "照抄附件上的類別名稱", "name_zh": "繁體中文名稱", "share": "照抄的百分比", "yoy": "照抄的年增率或 null"}}
    ]
  }},
  "region": 與 product 相同結構，或 null,
  "customers": ["客戶"],
  "biz_model": "商業模式一行說明（代工、JDM、ODM、自有品牌等）",
  "moat": "核心競爭優勢一行說明",
  "summary": "2-3句業務摘要"
}}""",

    "product_mix_check": """附件是從公司公告文件擷取的頁面。請依序讀出下列每一張表：
{data}

規則：
- 逐字照抄印在上面的類別名稱與百分比（如 "74.7%"、"25-30%"），不可計算、估計或從圖形長短推測；合計列不要列。
- 同一頁若有多個期間，只讀指定期間的那一組。
- of_total_revenue：這些百分比的分母是不是「公司合併總營收」。
- yoy：該類別的營收年增率；沒有印出就填 null。
- 只列占營收比重的項目，金額不要列。找不到指定的表，lines 填空陣列。

請嚴格以 JSON 格式回覆（不含 markdown code block，直接輸出純 JSON），tables 的順序與上面相同：
{{
  "tables": [
    {{"of_total_revenue": true 或 false, "lines": [{{"name": "類別名稱", "share": "百分比", "yoy": "年增率或 null"}}]}}
  ]
}}
{extra}""",

    "llm_debate": """你是台股投資委員會的「魔鬼代言人」，負責覆核程式規則產出的決策。

以下 JSON 是多代理系統對數檔個股的分析與建議。每檔已附：
- analysts：四面向評分與訊號（coverage 為 "none" 表示查無資料、已排除於加權外，不是利空）
- decision：規則產出的行動、進場區、停損、目標價
- rule_check：程式先算好的風險報酬比等硬指標（數字已驗算，直接引用，不要自己重算）

分析日期：{date}

你的任務**不是**重新評分，而是找出規則看不見的問題。針對每一檔：
1. bull / bear：各 1-3 條最強的論點，須引用上面的具體數字
2. risk_objection：這個建議最可能錯在哪裡？特別注意 rule_check 標記的異常
   （例如目標價低於進場價、停損距離過寬、單一面向獨大卻報高信心）
3. verdict：對規則建議的覆核結論，只能是 "維持" / "降級" / "升級" 三者之一
4. reason：一句話說明 verdict 的理由

規則已經考慮過的東西不必重複；沒有異議就寫「無」，不要為了湊字數而編造風險。

請嚴格以 JSON 格式回覆（不含 markdown code block，直接輸出純 JSON），
key 為股票代號字串：
{{
  "2330": {{
    "bull": ["論點1"],
    "bear": ["論點1"],
    "risk_objection": "最可能的錯誤",
    "verdict": "維持",
    "reason": "一句話理由"
  }}
}}

個股資料：
{data}
{extra}""",

    "fundamental_homework": """你是台股基本面研究員，請為以下公司做一份「基本面功課」的質性研究。
附件是該公司自己公告的文件（{extra}）。只能根據附件與下列量化數據撰寫，附件沒提到的就留空陣列，不可憑記憶補充。

公司與量化數據：
{data}
資料日期：{date}

請整理：
1. business：公司在做什麼、主要產品線與商業模式（3-4 句）
2. customers / competitors：主要客戶與主要競爭對手（各 2-4 個，每個附一句定位說明）
3. catalysts：近期題材與成長催化（2-4 條，每條一句）
4. risks：三大風險（每條一句）
5. verdict：綜合判斷（2-3 句），必須引用上面提供的量化數據（如營收 YoY、毛利率走勢、PE 百分位）佐證

請嚴格以 JSON 格式回覆（不含 markdown code block，直接輸出純 JSON）：
{{
  "business": "業務說明",
  "customers": ["客戶：定位說明"],
  "competitors": ["競爭者：定位說明"],
  "catalysts": ["題材1"],
  "risks": ["風險1", "風險2", "風險3"],
  "verdict": "綜合判斷"
}}""",
}

# 503/429 可重試的狀態碼
_RETRYABLE_CODES = {429, 503}

# 單次請求逾時（秒）。未設上限時 CI 會整個卡死等不到回應。
DEFAULT_TIMEOUT = 90


def _collect_keys(prefix: str) -> list[str]:
    """依序收集 <prefix>, <prefix>_1, <prefix>_2, ... 的環境變數值（去重、保序）。

    序號中斷即停止掃描，例如設了 _1 未設 _2 則 _3 不會被讀取。
    """
    keys: list[str] = []
    primary = os.environ.get(prefix, "")
    if primary:
        keys.append(primary)
    i = 1
    while True:
        k = os.environ.get(f"{prefix}_{i}", "")
        if not k:
            break
        if k not in keys:
            keys.append(k)
        i += 1
    return keys


def collect_api_keys() -> list[str]:
    """依序收集所有可用 key：GEMINI_API_KEY, GEMINI_API_KEY_1, GEMINI_API_KEY_2, ..."""
    return _collect_keys("GEMINI_API_KEY")


def collect_groq_keys() -> list[str]:
    """依序收集所有可用 key：GROQ_API_KEY, GROQ_API_KEY_1, GROQ_API_KEY_2, ..."""
    return _collect_keys("GROQ_API_KEY")


def call_groq(
    prompt: str,
    *,
    model: str | None = None,
    temperature: float | None = None,
    json_output: bool = False,
    timeout: int = DEFAULT_TIMEOUT,
    keys: list[str] | None = None,
) -> str:
    """送出單次 Groq 請求，介面與 call_gemini 對稱，內含多 Key 輪替與 429 重試。

    Groq 採 OpenAI 相容格式，與 Gemini 的差異僅在認證位置、請求結構與回應路徑。
    此處不提供 pdfs 參數：需要讀附件的任務一律留在 Gemini，
    而不是讓模型用訓練截止前的舊資料作答。

    Args:
        prompt: 已組好的完整提示詞
        model: 模型名稱，預設取 GROQ_MODEL 環境變數
        temperature: 取樣溫度，None 表示用 API 預設
        json_output: 要求回傳 JSON 物件（Groq 規定提示詞須含 "JSON" 字樣）
        timeout: 單次請求逾時秒數
        keys: 自訂 Key 清單，預設由環境變數收集

    Returns:
        模型回覆的純文字

    Raises:
        ValueError: 未設定任何 API Key
        RuntimeError: 所有 Key 與重試都失敗
    """
    keys = keys if keys is not None else collect_groq_keys()
    if not keys:
        raise ValueError("GROQ_API_KEY 未設定")

    model = model or GROQ_DEFAULT_MODEL
    body: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
    }
    if temperature is not None:
        body["temperature"] = temperature
    if json_output:
        body["response_format"] = {"type": "json_object"}

    payload = json.dumps(body).encode("utf-8")
    last_error: Exception | None = None

    # 429 → 換 key；5xx → 等待後同 key 重試，最多 3 次（與 Gemini 路徑一致）
    _5xx_retries = 3
    attempt = 0
    while attempt < len(keys):
        req = urllib.request.Request(
            GROQ_API_URL,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {keys[attempt]}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                return result["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", "replace")
            last_error = RuntimeError(f"Groq API 錯誤 {e.code}: {err_body}")
            if e.code == 429:
                if attempt < len(keys) - 1:
                    wait = 3 * (attempt + 1)
                    print(f"  [groq] key[{attempt}] 回傳 429，{wait}s 後換下一組 key…")
                    time.sleep(wait)
                    attempt += 1
                    _5xx_retries = 3
                else:
                    raise last_error from e
            elif 500 <= e.code < 600:
                if _5xx_retries > 0:
                    _5xx_retries -= 1
                    print(f"  [groq] key[{attempt}] 回傳 {e.code}，等 30s 後重試（剩 {_5xx_retries} 次）…")
                    time.sleep(30)
                elif attempt < len(keys) - 1:
                    print(f"  [groq] key[{attempt}] {e.code} 重試耗盡，換下一組 key…")
                    attempt += 1
                    _5xx_retries = 3
                else:
                    raise last_error from e
            else:
                raise last_error from e
        except OSError as e:
            # URLError、TimeoutError 等連線層錯誤（HTTPError 已在上面先攔下）。
            # 正規化為 RuntimeError，call_llm 才會包成「兩邊皆失敗」而不是讓原始例外穿出去
            raise RuntimeError(f"Groq 連線失敗：{e}") from e
        except (KeyError, IndexError, TypeError) as e:
            raise RuntimeError(f"Groq 回應格式非預期：{type(e).__name__} {e}") from e

    raise last_error  # type: ignore


def _gemini_text(result: dict) -> str:
    """取出 Gemini 回應的全部文字。

    回應可能拆成多個 part，只取 parts[0] 會截斷內容，
    JSON 任務因此解析失敗。思考摘要（thought=True）不屬於答案，略過。

    Raises:
        KeyError / IndexError: 回應無 candidates 或 parts（例如安全阻擋）
    """
    parts = result["candidates"][0]["content"]["parts"]
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    if not text:
        raise KeyError("回應不含文字")
    return text


def call_gemini(
    prompt: str,
    *,
    model: str = DEFAULT_MODEL,
    pdfs: list[bytes] | None = None,
    temperature: float | None = None,
    json_output: bool = False,
    timeout: int = DEFAULT_TIMEOUT,
    keys: list[str] | None = None,
) -> str:
    """送出單次 Gemini 請求，內含多 Key 輪替與 429/503 重試。

    這是全專案唯一的 Gemini HTTP 出口；agents/gemini_text.py 亦委派至此，
    以免重試與輪替邏輯散落兩處各修一次。

    Args:
        prompt: 已組好的完整提示詞
        model: 模型名稱
        pdfs: 附件 PDF 原始內容，置於提示詞之前
        temperature: 取樣溫度，None 表示用 API 預設
        json_output: 要求回傳 application/json
        timeout: 單次請求逾時秒數
        keys: 自訂 Key 清單，預設由環境變數收集

    Returns:
        模型回覆的純文字

    Raises:
        ValueError: 未設定任何 API Key
        RuntimeError: 所有 Key 與重試都失敗，或連線層／回應格式錯誤
    """
    keys = keys if keys is not None else collect_api_keys()
    if not keys:
        raise ValueError("GEMINI_API_KEY 未設定")

    parts: list[dict[str, Any]] = [
        {"inline_data": {"mime_type": "application/pdf", "data": base64.b64encode(p).decode()}}
        for p in pdfs or []
    ]
    body: dict[str, Any] = {"contents": [{"parts": parts + [{"text": prompt}]}]}

    gen_cfg: dict[str, Any] = {}
    if temperature is not None:
        gen_cfg["temperature"] = temperature
    if json_output:
        gen_cfg["responseMimeType"] = "application/json"
    if gen_cfg:
        body["generationConfig"] = gen_cfg

    payload = json.dumps(body).encode("utf-8")
    last_error: Exception | None = None

    # 429／key 失效 → 換 key（不同 project 配額）；503 → 等待後同 key 重試，最多 3 次
    _503_retries = 3
    attempt = 0
    while attempt < len(keys):
        key = keys[attempt]
        url = GEMINI_API_URL.format(model=model, key=key)
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                return _gemini_text(result)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", "replace")
            last_error = RuntimeError(f"Gemini API 錯誤 {e.code}: {err_body}")
            if e.code in (401, 403, 429) or 'API_KEY_INVALID' in err_body:
                # 配額耗盡或 key 被撤銷（400 API_KEY_INVALID／401／403）→ 換下一組 key
                if attempt < len(keys) - 1:
                    wait = 3 * (attempt + 1)
                    print(f"  [gemini] key[{attempt}] 回傳 {e.code}，{wait}s 後換下一組 key…")
                    time.sleep(wait)
                    attempt += 1
                    _503_retries = 3  # 新 key 重置 503 重試次數
                else:
                    raise last_error from e
            elif e.code == 503:
                # 伺服器繁忙 → 等 30s 後重試同一 key（最多 3 次再換 key）
                if _503_retries > 0:
                    _503_retries -= 1
                    print(f"  [gemini] key[{attempt}] 回傳 503，等 30s 後重試（剩 {_503_retries} 次）…")
                    time.sleep(30)
                elif attempt < len(keys) - 1:
                    print(f"  [gemini] key[{attempt}] 503 重試耗盡，換下一組 key…")
                    attempt += 1
                    _503_retries = 3
                else:
                    raise last_error from e
            else:
                raise last_error from e
        except OSError as e:
            # URLError、TimeoutError 等連線層錯誤皆為 OSError 子類。
            # 換 Key 無助於連線問題（同一端點），故不重試，直接正規化為
            # RuntimeError 讓 call_llm 得以接手退往 Groq —— 這正是備援
            # 最該發揮作用的情境。
            raise RuntimeError(f"Gemini 連線失敗：{e}") from e
        except (KeyError, IndexError) as e:
            # 回應結構非預期（例如安全阻擋時沒有 candidates）。換 Key 同樣無用。
            raise RuntimeError(f"Gemini 回應格式非預期：{type(e).__name__} {e}") from e

    raise last_error  # type: ignore


def call_llm(
    prompt: str,
    *,
    model: str | None = None,
    pdfs: list[bytes] | None = None,
    temperature: float | None = None,
    json_output: bool = False,
    timeout: int = DEFAULT_TIMEOUT,
    allow_fallback: bool = True,
    gemini_keys: list[str] | None = None,
) -> str:
    """以 Gemini 為主、Groq 為備援送出請求。

    Gemini 仍是預設供應商（免費額度大、能讀 PDF）。只有在 Gemini
    的所有 Key 都耗盡或持續失敗時才退到 Groq，且僅限不需要附件的任務。

    不退回 Groq 的情況：
      1. 帶有 pdfs —— Groq 讀不到附件
      2. allow_fallback=False —— 呼叫端明確禁止（例如 DOCUMENT_TASKS）
      3. 未設定 GROQ_API_KEY

    Args:
        allow_fallback: 是否允許在 Gemini 失敗時改用 Groq
        gemini_keys: 自訂 Gemini Key 清單，預設由環境變數收集
        其餘參數語意同 call_gemini

    Returns:
        模型回覆的純文字

    Raises:
        ValueError: 兩邊都沒有可用的 API Key
        RuntimeError: Gemini 失敗且無法（或不允許）退回 Groq
    """
    try:
        return call_gemini(
            prompt,
            model=model or DEFAULT_MODEL,
            pdfs=pdfs,
            temperature=temperature,
            json_output=json_output,
            timeout=timeout,
            keys=gemini_keys,
        )
    except (RuntimeError, ValueError) as gemini_err:
        if pdfs:
            print("  [llm] 此任務需讀附件，不退回 Groq")
            raise
        if not allow_fallback:
            raise
        if not collect_groq_keys():
            print("  [llm] GROQ_API_KEY 未設定，無備援可用")
            raise

        print(f"  [llm] Gemini 失敗（{str(gemini_err)[:120]}）→ 改用 Groq 備援")
        try:
            text = call_groq(
                prompt,
                temperature=temperature,
                json_output=json_output,
                timeout=timeout,
            )
        except (RuntimeError, ValueError) as groq_err:
            raise RuntimeError(
                f"Gemini 與 Groq 皆失敗。Gemini: {gemini_err} / Groq: {groq_err}"
            ) from groq_err
        print(f"  [llm] Groq 備援成功（model={GROQ_DEFAULT_MODEL}）")
        return text


class GeminiWriter:
    def __init__(self, model: str = DEFAULT_MODEL):
        # 只要任一供應商可用即可建構。Gemini Key 暫時缺失或被撤銷時，
        # 不需附件的任務仍能經 call_llm 走 Groq 備援；若在此就
        # 拒絕建構，備援等於形同虛設。需附件的任務仍會在
        # generate() 階段因 allow_fallback=False 而正確失敗。
        keys = collect_api_keys()
        if not keys and not collect_groq_keys():
            raise ValueError("GEMINI_API_KEY 與 GROQ_API_KEY 皆未設定")

        self._keys = keys
        self.model = model

    def generate(self, task: str, context: dict[str, Any], pdfs: list[bytes] | None = None,
                 allow_fallback: bool = True) -> str:
        """
        生成文字。503/429 時自動輪替備用 Key，必要時退回 Groq（實作見 call_llm）。

        Args:
            task: PROMPTS 中定義的任務類型
            context: 包含 data, date, extra 等欄位的 dict
            pdfs: 附件 PDF；DOCUMENT_TASKS 必須提供，否則拋 ValueError
            allow_fallback: Gemini 失敗時是否允許改用 Groq。DOCUMENT_TASKS 一律強制關閉

        Returns:
            生成的文字字串
        """
        if task not in PROMPTS:
            raise ValueError(f"未知 task: {task}，可用：{list(PROMPTS.keys())}")

        data = context.get("data", {})
        prompt = PROMPTS[task].format(
            data=json.dumps(data, ensure_ascii=False, indent=2) if isinstance(data, (dict, list)) else str(data),
            date=context.get("date", ""),
            extra=context.get("extra", ""),
        )

        if task in DOCUMENT_TASKS:
            if not pdfs:
                raise ValueError(f"{task} 必須附上公司文件，不可憑記憶作答")
            allow_fallback = False

        return call_llm(
            prompt,
            model=self.model,
            pdfs=pdfs,
            allow_fallback=allow_fallback,
            gemini_keys=self._keys,
        )


if __name__ == "__main__":
    writer = GeminiWriter()
    text = writer.generate("daily_summary", {
        "date": "20260419",
        "data": {"族群": "光通訊", "漲幅": "3.2%", "成交量": "高"},
        "extra": "請特別提到外資動向",
    })
    print(text)
