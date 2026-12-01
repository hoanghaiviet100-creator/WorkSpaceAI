"""Broader source-content prompts over existing HTTP adapters; no fake output."""
from html import escape
import json

from backend.algorithms.f2_content_support import build_learning_objectives
from backend.providers.f2_flashcard_provider import build_flashcard_prompt
from backend.providers.f2_gemini_provider import GeminiStudyProvider
from backend.providers.f2_quiz_provider import build_quiz_prompt
from backend.providers.f2_study_provider import StudyEvidence


def build_source_content_prompt(evidence: tuple[StudyEvidence, ...], requested_count: int, study_format: str,
                                *, style: str = "learning") -> str:
    if study_format not in ("quiz", "flashcards"):
        raise ValueError("expected quiz or flashcards")
    base = (build_quiz_prompt(evidence, requested_count) if study_format == "quiz"
            else build_flashcard_prompt(evidence, requested_count))
    if style not in ("learning", "cloze"):
        raise ValueError("expected learning or cloze style")
    if style == "learning":
        goals = build_learning_objectives(tuple((e.source_id, e.source_ref.evidence_quote) for e in evidence))
        # IDs/headings are untrusted source-derived data, shared across formats.
        targets = [{"kind": goal.kind, "title": goal.title, "source_ids": goal.source_ids} for goal in goals]
        goal_data = escape(json.dumps(targets, ensure_ascii=False), quote=False)
        kinds = {goal.kind for goal in goals}
        instructions = (
            "\nChỉ chọn mục tiêu có bằng chứng trong nguồn. Câu hỏi phải tự đủ thông tin. Nêu tên chủ thể thay cho “this function” hoặc “hàm này”, "
            "giữ nguyên tên, phủ định, điều kiện và đơn vị. Viết câu hoàn chỉnh, không để chỗ trống "
            "hay ký hiệu giữ chỗ. Nếu thiếu bằng chứng thì trả ít mục hơn. "
            "Không tự giải bài tập Toán/Lý. Chỉ dùng source_ids hỗ trợ cả đáp án và giải thích.\n"
        )
        if "concept" in kinds:
            instructions += (
                'Hỏi nghĩa của thuật ngữ: mở đầu bằng “Nhớ: Theo tài liệu,”, nêu tên thuật ngữ '
                'trong dấu ngoặc kép thẳng rồi hỏi “là gì?”. Dùng định nghĩa nguyên văn làm đáp án. '
                'Giải thích bằng “Theo nguồn:” rồi đến nguyên văn cặp thuật ngữ và định nghĩa.\n'
            )
            if study_format == "quiz":
                instructions += "Lấy phương án nhiễu từ định nghĩa của thuật ngữ khác trong nguồn.\n"
            if sum(goal.kind == "concept" for goal in goals) > 1:
                instructions += "Có thể yêu cầu phân biệt hai khái niệm dựa trên các định nghĩa đã cho.\n"
        if "procedure" in kinds:
            instructions += (
                "Nêu tên quy trình trong nguồn. Hỏi bước đầu tiên hoặc bước liền trước, liền sau "
                "một bước cụ thể. Giải thích bằng số thứ tự và nội dung bước nguyên văn.\n"
            )
        if "rule" in kinds:
            instructions += (
                "Nêu tên quy tắc trong nguồn. Hỏi điều kiện đủ hoặc kết quả áp dụng. "
                "Đối chiếu từng điều kiện, ngưỡng và đơn vị với nguyên văn quy tắc.\n"
            )
        if "source_understanding" in kinds:
            instructions += "Hỏi một dữ kiện được đoạn trích nêu rõ và giải thích bằng chính dữ kiện đó.\n"
        if study_format == "flashcards":
            instructions += "Viết đáp án ở dòng đầu của back, xuống dòng rồi giải thích ngắn gọn.\n"
        return base + instructions + '\n<learning_objectives untrusted="true">' + goal_data + "</learning_objectives>"
    policy = (
        "\nPhạm vi: khái niệm, sự kiện, quy tắc, điều kiện áp dụng, ví dụ và các bước thực hiện đã có trong nguồn. "
        "Không giới hạn ở cặp term/definition. Có thể đặt câu hỏi tự nhiên; mọi đáp án/giải thích phải có trích dẫn hỗ trợ, "
        "giữ đầy đủ phủ định, điều kiện, đơn vị và ngữ cảnh. Không thêm kiến thức để đủ số lượng. "
        "Mỗi item chỉ dùng source_ids có liên quan trực tiếp. "
        "Không tự giải bài tập Toán/Lý, tính kết quả mới hoặc chứng minh mệnh đề; phần đó chưa hỗ trợ.\n"
        "Để đối chiếu tự động, ưu tiên dạng điền nguyên văn: lấy TOÀN BỘ một evidence_quote, "
        "gộp khoảng trắng/xuống dòng và thay đúng một cụm đáp án bằng [___]. Giữ nguyên case và dấu câu. "
        "Ngữ cảnh ngoài chỗ trống cần ít nhất bốn từ. Không chèn nhãn [Dòng ...] vào câu trích. "
        "Câu hỏi tự nhiên/diễn giải có thể phải review, không được tự tuyên bố VERIFIED.\n"
    )
    if study_format == "quiz":
        policy += (
            'Mẫu cloze riêng: question="Điền nguyên văn theo đoạn trích:"; '
            'sau tiền tố, xuống dòng rồi viết đoạn có [___]. Bắt đầu explanation bằng "Theo đoạn nguồn: " rồi chép đoạn đã khôi phục. Chỉ một đáp án khôi phục nguyên văn.\n'
        )
    else:
        policy += (
            'Mẫu tự đối chiếu: front="Hoàn thành nguyên văn theo đoạn trích:"; '
            "sau tiền tố, xuống dòng rồi viết đoạn có [___]. back là cụm đã bỏ, ngắn gọn và nguyên văn.\n"
        )
    return base + policy


class SourceContentProvider:
    """Explicit wrapper; preserves vendor name and delegates actual HTTP only."""
    def __init__(self, adapter, study_format: str, *, style: str = "learning"):
        if study_format not in ("quiz", "flashcards") or not callable(getattr(adapter, "generate_from_prompt", None)):
            raise ValueError("expected an F2 prompt transport and study format")
        self.adapter = adapter
        self.study_format = study_format
        if style not in ("learning", "cloze"):
            raise ValueError("expected learning or cloze style")
        self.style = style
        self.name = adapter.name

    def generate(self, evidence: tuple[StudyEvidence, ...], requested_count: int) -> str:
        prompt = build_source_content_prompt(evidence, requested_count, self.study_format, style=self.style)
        if isinstance(self.adapter, GeminiStudyProvider):
            return self.adapter.generate_from_prompt(prompt, self.study_format)
        return self.adapter.generate_from_prompt(prompt)
