# WorkspaceAI — Kế hoạch hoàn thiện trước khi triển khai

**Ngày đối chiếu:** 30/11/2026 · **Mốc mã nguồn:** `4cf4266` · **Phạm vi đề xuất:** bản đầu cho nhiều người dùng, mỗi người có workspace riêng. Tài liệu này dùng để giao việc và nghiệm thu.

**Quyết định hiện tại: chưa nên mở dịch vụ cho người dùng bên ngoài.** Có ba lỗi ảnh hưởng trực tiếp đến niềm tin của người dùng: F1 có thể đánh dấu một ý là đã kiểm chứng sau khi kiểm tra thất bại, lựa chọn Ollama có thể dẫn tới gửi nội dung sang Gemini, và luồng email có thể tác động tới file ngoài phạm vi người dùng đã duyệt. Đồng thời, Studio hiện tạo bộ học trong trình duyệt dù backend đã có bộ sinh và kiểm chứng riêng.

## 1. Người dùng cần làm được gì?

| Tính năng | Trải nghiệm cần bàn giao | Bằng chứng nghiệm thu |
|---|---|---|
| **F1 · Hỏi đáp và tóm tắt** | Chọn tài liệu, đặt câu hỏi tự nhiên, nhận câu trả lời mạch lạc và đủ từng ý. Mở được bằng chứng ngay tại câu trả lời. Bấm câu hỏi gợi ý để đào sâu đúng chủ đề. | Dùng tài liệu mới ngoài bộ demo. Người đọc đối chiếu được từng kết luận, nhận ra phần tài liệu còn thiếu hoặc mâu thuẫn và hỏi tiếp được trong cùng phạm vi nguồn. |
| **F2 · Quiz và flashcard** | Chọn nguồn, chủ đề, loại bộ học và số lượng. Làm quiz, xem giải thích, lật thẻ, đánh dấu đã nhớ và học tiếp sau khi quay lại. | Một người học tạo được cả hai loại từ tài liệu của mình. Đáp án, mặt sau của thẻ và nguồn dẫn đều khớp. Sau khi mở lại workspace, bộ học và tiến độ còn nguyên. |
| **F3 · Gửi email theo yêu cầu** | Yêu cầu soạn mail bằng ngôn ngữ tự nhiên, kiểm tra người nhận, nội dung và tệp, sửa nháp rồi xác nhận gửi. Xem được trạng thái sau khi gửi. | Hộp thư thử nghiệm nhận đúng một thư khớp với bản duyệt. Nháp thiếu người nhận vẫn sửa được. Nhấn gửi hai lần hoặc tải lại trang không tạo thư thứ hai. |

## 2. P0 — Sửa trước khi cho người dùng đưa dữ liệu thật vào hệ thống

### F3 · Bảo vệ tệp và quyền gửi

- [ ] Client chỉ gửi ID tài liệu. Server kiểm tra quyền của người dùng với workspace và từng tài liệu, rồi tự tra phiên bản tệp trong kho upload. Chỉ dùng tệp thường do hệ thống quản lý, áp hạn mức số lượng và tổng dung lượng. Dùng metadata để xử lý CSV trống thay cho truy cập `workspace_repository.tasks`. Tệp nguồn vẫn còn sau khi gửi. Tác vụ dọn dẹp chỉ xử lý bản sao tạm mà chính tác vụ đã tạo.
- [ ] Hợp nhất luồng Chat, Studio và soạn tay quanh một bản nháp có ID duy nhất. Chat chỉ dùng nguồn được chọn. Thiếu người nhận thì lưu nháp hoặc hỏi bổ sung. Sửa mọi nơi đang gọi `/api/email/generate` trước khi thay thế hoặc bỏ endpoint. Loại địa chỉ, tên người và chữ ký demo khỏi bản gửi.
- [ ] Server lưu bản duyệt gồm To, CC nếu hỗ trợ, tiêu đề, nội dung và danh sách tệp với ID, phiên bản, tên hiển thị, mã băm nội dung. Cả lúc duyệt lẫn trước khi gửi phải kiểm tra cùng một biểu diễn. Bất kỳ trường nào thay đổi đều cần duyệt lại. Frontend báo bản nháp đã thay đổi; quyết định cho gửi thuộc về server. Bỏ tự duyệt trong Studio. Đường gửi thật chỉ chạy khi có xác nhận rõ ràng cho đúng phiên bản.
- [ ] Lưu trạng thái gửi bền vững và giành quyền gửi bằng cập nhật nguyên tử để hai request đồng thời chỉ tạo một lần gửi. Phân biệt gửi mô phỏng, SMTP đã chấp nhận, lỗi xác định và chưa rõ kết quả. Nếu mất kết nối sau khi bàn giao cho SMTP, hiển thị `DELIVERY_UNKNOWN` và chặn tự động gửi lại. Nếu bản đầu chỉ hỗ trợ một người nhận, giao diện chỉ hiển thị những trường gửi được; nếu mở CC/nhiều người nhận thì phải hỗ trợ xuyên suốt từ duyệt tới SMTP.

**Nghiệm thu:** Chạy kiểm tra với tài liệu thuộc hai workspace, tệp đổi nội dung nhưng giữ nguyên tên, nháp được sửa ở tab khác, CSV rỗng, gửi đồng thời và timeout. Tệp sai quyền bị từ chối, tệp gốc vẫn còn, SMTP chỉ nhận đúng phiên bản đã duyệt. Bộ test tự động dùng transport mô phỏng. Ở staging, thực hiện riêng một lần gửi có chủ đích tới hộp thư thử và đối chiếu nội dung cùng tệp nhận được. [Dịch vụ email](../backend/services/email_service.py) · [Máy trạng thái email](../backend/algorithms/email_state_machine.py) · [API frontend](../frontend/src/api.ts)

### F1 · Trung thực về bằng chứng và nơi xử lý tài liệu

- [ ] Bỏ nhánh tự gán `VERIFIED_FUZZY` và `0.75` khi toàn bộ claim trượt. Tách hai câu hỏi kiểm chứng: *đoạn trích có tồn tại đúng vị trí, phiên bản không?* và *đoạn đó có chứng minh kết luận này không?* Phép so khớp văn bản chỉ trả lời câu thứ nhất. Một kết luận sai số, sai đơn vị, đảo phủ định hoặc đổi điều kiện phải bị loại kể cả khi trích dẫn đúng nguyên văn.
- [ ] Trả một `answer` tổng hợp từ **những ý có bằng chứng**, kèm liên kết từ từng ý đến trích dẫn. Nếu một ý bị loại thì bỏ hoặc sửa cả câu tương ứng trong phần tổng hợp. Với bằng chứng một phần, trả lời phần có căn cứ và chỉ rõ phần còn thiếu. Khi không đủ căn cứ, trả trạng thái thiếu bằng chứng và gợi ý cụ thể tài liệu cần bổ sung. Lỗi model hoặc lỗi đọc file cần có thông báo riêng.
- [ ] Áp dụng một quy tắc chọn provider cho Q&A, tóm tắt, Study và soạn email. Chọn local thì nội dung ở local, kể cả khi đã cấu hình cloud key. Hiển thị lỗi hoặc cho người dùng chủ động chọn provider khác. Khi hoạt động offline, phần trích nguyên văn phải được ghi rõ là đoạn tìm thấy trong nguồn. Gỡ câu trả lời hardcode theo tên file demo.

**Nghiệm thu:** Trường hợp mọi claim sai phải trả về thiếu bằng chứng. Trường hợp một trong ba ý sai phải giữ hai ý đúng và loại ý sai ở cả đoạn tổng hợp. Khi cấu hình cả Ollama và Gemini rồi ngắt Ollama, bộ ghi nhận HTTP phải cho thấy **0 request chứa nội dung gửi tới cloud** khi đang chọn local. [Luồng Q&A](../backend/services/qa_service.py) · [Bộ chọn và gọi model](../backend/providers/llm_provider.py)

### Quyền truy cập, dữ liệu và cấu hình triển khai

- [ ] Thay đăng nhập mô phỏng bằng phiên xác thực có hết hạn. Server kiểm tra quan hệ người dùng–workspace cho danh sách, tìm kiếm, xem trang, đổi tên, xóa nguồn, chat, quiz/thẻ, bài làm, nháp, tệp và nhật ký gửi. Header workspace chỉ định phạm vi yêu cầu; server phải xác nhận quyền. Tách chỉ mục tìm kiếm và cache theo workspace/phiên bản để câu trả lời và câu hỏi gợi ý cũng không lẫn dữ liệu.
- [ ] Giới hạn quyền đổi provider, key và cấu hình SMTP. Cấu hình cá nhân thuộc đúng người dùng; cấu hình toàn dịch vụ thuộc quản trị viên. Chuyển Gemini key sang header, lọc thông tin nhạy cảm khỏi log, giới hạn CORS theo origin và bật HTTPS khi công khai. Cấu hình mẫu dùng `EMAIL_DISPATCH_MODE=local_mock`; bật SMTP thật một cách tường minh và kiểm tra cấu hình trước khi cho gửi.
- [ ] Đề xuất **SQLite cho lần triển khai một instance**. Dùng lớp repository hiện có, thêm migration có phiên bản cho users, workspaces, tài liệu/chunk, chat, nguồn dẫn, bộ học, lần làm bài, email, lần duyệt và kết quả gửi. Ánh xạ rõ enum từng tầng, khóa ngoại và khóa chính tự tăng phù hợp SQLite. Chỉ cài driver cho DB thực sự hỗ trợ. Bỏ seed tài liệu demo khi khởi động production. Với dữ liệu cũ, chỉ nhập vào workspace có chủ sở hữu xác định.
- [ ] Mount volume riêng cho DB và nội dung upload, sao lưu và thử khôi phục cả hai. Gắn ID phiên bản để trang trích dẫn cũ mở đúng bản hoặc báo nguồn đã đổi. Dùng transaction cho ghi/xóa tài liệu và chuyển trạng thái gửi. Với chỉ mục RAM, bảo vệ việc cập nhật và đọc đồng thời, công bố phiên bản mới sau khi xây xong. Khóa Python chỉ có hiệu lực trong một process.

**Nghiệm thu:** Hai tài khoản dùng các file trùng tên vẫn chỉ thấy nguồn, câu trả lời, bộ học và thư của mình. Tạo lại container rồi mở lại workspace phải xem được tệp gốc, đúng trang dẫn, lịch sử chat, bộ học và trạng thái gửi. Khôi phục bản sao lưu vào môi trường trắng và lặp lại kiểm tra. [Schema SQLite](../database/schema_sqlite.sql) · [Điểm khởi động backend](../backend/main.py) · [Cấu hình container](../docker-compose.yml)

## 3. P1 — Hoàn thiện ba luồng trên giao diện trước khi phát hành

### F1 · Trả lời đủ câu hỏi, gợi ý đúng ngữ cảnh

1. **Hiểu phạm vi.** Giữ nguồn đã chọn và ngữ cảnh hội thoại khi người dùng hỏi tiếp. Phân biệt hỏi chi tiết, liệt kê đầy đủ, so sánh nhiều nguồn, tóm tắt chương và tóm tắt toàn bộ. Hỏi lại khi cụm như “chương đó” có nhiều cách hiểu. Khi hai bản tài liệu mâu thuẫn, trình bày cả hai cùng phiên bản/ngày nếu có.
2. **Truy xuất đủ ý.** Với câu nhiều vế, tìm dẫn chứng cho từng vế. Với yêu cầu “liệt kê tất cả”, duyệt các phần liên quan và gộp kết quả trùng. Tóm tắt tài liệu dài theo mục rồi tổng hợp, giữ nguồn ở từng bước và nêu rõ phần chưa đọc được. Kiểm tra phần cuối tài liệu, bảng, đơn vị và công thức trên tài liệu thật.
3. **Hiển thị câu trả lời.** Chat luôn hiển thị câu trả lời tổng hợp kể cả khi có evidence. Bấm nguồn mở đúng tài liệu, trang và dòng. Xác thực cấu trúc JSON, page/line và ID; lấy hash/version từ đúng nguồn. Khai báo `section` nếu giao diện dùng tiêu đề mục. Bỏ phụ thuộc vào `thinking`; bằng chứng và giải thích ngắn theo nguồn đủ để người dùng kiểm tra. Dùng trình hiển thị công thức như KaTeX khi hỗ trợ tài liệu Toán, có cách đọc được nếu cú pháp lỗi.
4. **Gợi ý có ích.** Sau câu trả lời, đề xuất khoảng 2–3 câu hỏi có thể trả lời từ nguồn đang chọn. Ví dụ, khi người dùng hỏi “Bài cuối kỳ nộp gì?”, nếu đề cương có các mục tương ứng thì gợi ý “Mỗi phần được chấm bao nhiêu điểm?” hoặc “Nhóm phải nộp trước ngày nào?”. Loại câu lặp, tên demo và lời gợi ý không có nguồn. Khi nguồn thiếu, ưu tiên chỉ dẫn bổ sung nguồn. Bấm gợi ý phải tiếp tục đúng hội thoại.

**Bài đánh giá phát hành đề xuất:** Chuẩn bị tối thiểu 30 câu do người đọc tài liệu soạn trước, có danh sách ý bắt buộc và đoạn nguồn đối chiếu. Bao phủ hỏi đơn, nhiều vế, nhiều tài liệu, tóm tắt chương/cuối file, câu nối tiếp, mâu thuẫn và ngoài nguồn. Chạy trên cấu hình model dự định phát hành. Ghi riêng (a) số câu được người đọc chấm đúng toàn bộ ý trên số câu trả lời được từ nguồn, (b) tỷ lệ ý bắt buộc được trả lời đúng, (c) số kết luận thiếu bằng chứng và (d) tỷ lệ gợi ý thực sự trả lời được từ nguồn. **Ngưỡng mở thử đề xuất** là ít nhất 90% cho (a), (b), (d), 0 kết luận sai được gắn nhãn đã kiểm chứng và tất cả ca ngoài nguồn được xử lý đúng. Báo cả tử số, mẫu số, phiên bản model và các ca trượt. Các ngưỡng này là mục tiêu đề xuất cho bộ thử, chưa phải kết quả đo.

### F2 · Đưa bộ sinh và kiểm chứng đã có vào Studio

1. Mở các route Study trên FastAPI cho chọn/kiểm tra nguồn, sinh quiz hoặc flashcard, xem bản nháp, bắt đầu phiên luyện tập, nộp bài và xem kết quả. Tái dùng các service Q02–Q06. Studio gọi cùng API cho cả tạo và học lại; DB giữ bộ học, phiên bản nguồn, tiến độ thẻ và lần nộp. Chuyển đường sinh điền khuyết ở trình duyệt sang chế độ rút trích offline có nhãn nếu còn dùng.
2. Quiz cần câu hỏi tự đủ ngữ cảnh, một đáp án đúng, phương án nhiễu hợp lý, giải thích và nguồn. Flashcard cần một ý rõ ở mặt trước, câu trả lời ngắn và nguồn ở mặt sau. Tôn trọng chủ đề, ngôn ngữ, số lượng, độ khó khi nguồn cho phép. Nếu chỉ tạo được 6/10 mục đạt yêu cầu, trả 6 mục và giải thích lý do.
3. Giữ riêng bản nháp, mục cần người xem lại và mục đủ điều kiện luyện tập. Q05 hiện bảo thủ với câu diễn giải. Có thể cho xem thử câu nháp, nhưng chỉ cấp điểm chính thức cho mục vượt điều kiện Q06. Bổ sung kiểm chứng nội dung cho câu hiểu/vận dụng theo từng nhóm đã được đánh giá. Server giữ đáp án tới lúc nộp, chấm theo số câu thực và kiểm tra lại nguồn khi tài liệu đổi.

**Nghiệm thu:** Trên cùng một tài liệu mới, tạo một quiz có câu kiểm tra hiểu nội dung và một bộ thẻ. Người đọc xác nhận đáp án duy nhất, độ chính xác, dẫn chứng và mức trùng lặp. Kiểm cả trường hợp nguồn ít, câu mơ hồ và tài liệu được thay phiên bản giữa hai lần học. Nộp bài hai lần không nhân đôi kết quả. Tải lại trình duyệt vẫn học tiếp được. [Luồng Studio hiện tại](../frontend/src/study-generator.ts) · [Quy ước quiz, draft và practice](f2/F2_STRUCTURED_QUIZ.md)

### F3 · Trải nghiệm gửi email

**Kịch bản phát hành:** “Soạn email gửi giảng viên xin xác nhận hạn nộp và đính kèm đề cương mình đã chọn.” Nếu thiếu địa chỉ, giao diện hỏi bổ sung. Màn duyệt cho sửa người nhận, tiêu đề, nội dung và tệp; hiển thị tên/kích thước tệp, người nhận cuối cùng và chế độ mô phỏng/gửi thật. Hạn nộp trong thư phải khớp nguồn; nếu chưa rõ, bản nháp diễn đạt thành câu hỏi. Sau khi bấm **Duyệt và gửi**, người dùng thấy kết quả và mở lại được bản đã gửi. Kiểm tra cùng kịch bản từ **Chat và Studio**, kể cả trường hợp người dùng hủy trước bước gửi.

## 4. Phạm vi nguồn, đối chiếu và hiệu năng

| Hạng mục | Quyết định đề xuất cho lần phát hành này |
|---|---|
| **Đọc tài liệu** | Bảo đảm PDF có lớp chữ, TXT, MD và CSV hoạt động từ upload đến xem nguồn. Giới hạn kích thước khi nhận theo luồng, kiểm tra loại/nội dung, xử lý file rỗng hoặc lỗi. PDF scan cần thông báo có thể hiểu và hành động được. Với DOCX/PPTX, bật sau khi kiểm nội dung, thứ tự và định vị đoạn/slide. File picker và tài liệu hướng dẫn phải khớp định dạng đang hỗ trợ. |
| **Nhập URL** | Ẩn thao tác ở bản đầu nếu chỉ lưu tiêu đề và URL. Khi bật, phải lấy được văn bản công khai, giới hạn thời gian/kích thước, kiểm soát truy cập mạng nội bộ và kiểm tra lại đích sau chuyển hướng. Thử URL lỗi, trang rỗng và một trang có nội dung để người dùng hỏi đáp được. |
| **Đối chiếu tiến độ** | F2 sản phẩm trong kế hoạch này là Quiz/Flashcard. Track C trong README còn yêu cầu đối chiếu liên tài liệu. Với bản dùng thử ba tính năng, đề xuất ẩn luồng đối chiếu demo và bỏ gợi ý dẫn vào nó. Nếu nghiệm thu môn học yêu cầu đối chiếu thì hạng mục này **chặn bản nộp**: nối yêu cầu từ tài liệu đã chọn với task CSV/UI thật, chỉ ra việc chưa làm, quá hạn hoặc xung đột, cho mở bằng chứng và kiểm thử với dữ liệu mới. |
| **Vận hành và hiệu năng** | Chuẩn hóa phiên bản Python được test cho máy dev, CI và image. Readiness kiểm DB/kho file và khả năng phục vụ của cấu hình đang dùng; lỗi provider tùy chọn thể hiện ở trạng thái của tính năng. Giới hạn tần suất và số yêu cầu đồng thời cho upload/chat/sinh bộ học/gửi mail. Ghi request ID, độ trễ, lỗi, kích thước và mức dùng RAM; che key, địa chỉ mail và nội dung tài liệu. Đo p95, RAM đỉnh và cập nhật chỉ mục đồng thời với corpus/tải mục tiêu. Chọn lazy-load, tách worker hoặc vector store sau khi có số đo trên máy triển khai. |

## 5. Thứ tự thực hiện và điều kiện phát hành

1. **Chốt bản tích hợp.** Handoff ngày 29/11 đánh giá `4cf4266` cộng thay đổi chưa commit ở ổ D. Worktree `7cc9` chỉ có commit nền trước khi thêm tài liệu này. Đối chiếu riêng các sửa đổi F1 ở ổ D và nhánh `origin/f1-refined` trước khi giao việc để giữ phần đã làm. Chốt một commit dùng chung cho CI và staging.
2. **Khôi phục kiểm thử ngay khi bắt đầu.** Bổ sung các fixture thật hoặc tái tạo được trong `tests/fixtures/f2_learning/`; cô lập SMTP trong test và gán đúng `settings.email_dispatch_mode`. Viết test hồi quy cho claim kiểm chứng sai và snapshot tệp, sửa triển khai để test hợp đồng qua. Mở rộng kiểm tra stdlib cho mọi module `backend/algorithms/`, kể cả bảy module F2. Giữ R2 thuần Python tất định. Sửa lỗi kiểu ở Home, Tasks, Studio, StudioEmail và kiểm tra callers trước khi bỏ mã cũ.
3. **Hoàn tất P0 rồi nối ba luồng P1.** Chốt hợp đồng nguồn, workspace, câu trả lời và bản duyệt trước khi nối giao diện. Có thể phát triển F1/F2/F3 song song dựa trên các hợp đồng này. Dùng dữ liệu thử tới khi quyền truy cập, persistence và gửi mail đạt tiêu chí P0.
4. **Chạy cổng phát hành trên cùng commit.** Từ checkout sạch: cài đúng dependency, `python verify.py`; trong `frontend/` chạy `pnpm install --frozen-lockfile`, `pnpm test` và `pnpm build`. Dockerfile phải chạy build có type-check. Khởi động Compose với volume mới, chạy thử từ trình duyệt cả ba kịch bản, ca hai tài khoản và ca tạo lại container/khôi phục backup. Ghi kết quả theo commit, cấu hình model và chế độ gửi.
5. **Quyết định mở dịch vụ.** Điều kiện đề xuất là toàn bộ P0, cả ba kịch bản P1, bộ đánh giá F1 và cổng build/test đạt trên staging. Chức năng tùy chọn còn dở phải ẩn ở cả điểm vào UI lẫn gợi ý chat. Nếu chỉ mới thử email mô phỏng hoặc dùng model giả, ghi rõ **chưa nghiệm thu gửi thật hoặc chất lượng model thật**.

**Số liệu nền để đối chiếu.** Handoff ghi backend 653 pass/29 fail. Lần đối chiếu ngày 30/11 với email mô phỏng cho 652 pass/27 fail ở worktree và 655 pass/27 fail ở checkout ổ D. Frontend có 34 pass/1 fail và type-check lỗi ở bốn file đã nêu. Dockerfile tại commit nền gọi Vite trực tiếp, có thể bỏ qua lỗi TypeScript. Các con số này mô tả lần kiểm tra trước, không thay cho kết quả của bản chuẩn bị phát hành. [Dockerfile frontend](../frontend/Dockerfile) · [Bộ kiểm tra backend](../verify.py) · [Phạm vi Track C](../README.md)
