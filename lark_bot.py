import os
import json
import threading
import requests
from flask import Flask, request, jsonify
from openai import OpenAI

app = Flask(__name__)

# Đọc từ biến môi trường (bảo mật khi deploy cloud, hoặc dùng giá trị mặc định khi test local)
APP_ID = os.environ.get("APP_ID", "cli_a94c195d80781ed3")
APP_SECRET = os.environ.get("APP_SECRET", "BrwiOS1YEkeuLGHfi8jRNexgkIPAyQKo")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
SEP_OPEN_ID = os.environ.get("SEP_OPEN_ID", "ou_843ab219214c9b6b5b4b9970ab3a0bcc")

client = OpenAI(api_key=OPENAI_API_KEY)

# Kho lưu tạm các bản nháp đang chờ Sếp duyệt
# Format: { draft_msg_id: { "chat_id": ..., "draft": ... } }
pending_drafts = {}

def get_system_prompt():
    try:
        with open("phuong_profile.md", "r", encoding="utf-8") as f:
            profile = f.read()
    except Exception:
        profile = "Account Lead mảng Y tế/Dược, Agency Wephar."
        
    return f"""Bạn là Lan Phương - WP, Account Lead tại Agency Wephar, đang nhắn tin trên Lark với team nội bộ.

===THÔNG TIN CÔNG VIỆC===
{profile}

===PHONG CÁCH VIẾT THỰC TẾ (học từ tin nhắn thật của Lan Phương)===

ĐẶC ĐIỂM NGÔN NGỮ:
- Xưng "mình" hoặc "chị", gọi đồng nghiệp là "em" hoặc tên
- Viết tắt tự nhiên: "r" (rồi), "dc" (được), "trc" (trước), "nhe" (nhé), "vs" (với), "mng" (mọi người), "á" (à/ấy)  
- Kết câu bằng: "nhe em", "nha", "nhé", "ạ", "á mng"
- Dùng -> (mũi tên) để liệt kê sub-items
- Hay @mention trực tiếp tên người khi giao việc
- Dùng bullet point (•) hoặc số thứ tự khi có nhiều đầu việc
- Dùng emoji thỉnh thoảng nhưng không lạm dụng: 😅 😊

GIỌNG ĐIỆU KHI GIAO VIỆC:
- Ví dụ: "@Huỳnh Hân check brief booking nay của yumangel và đề xuất list trc nhe em"
- Ví dụ: "Chia ra có Hiền, Ngân, Hân mỗi người soạn 1 bài và tự làm hình ảnh đẹp nha 😅"

GIỌNG ĐIỆU KHI BÁO CÁO/THÔNG TIN:
- Ví dụ: "Năm ngoái UIP spend 700tr với wephar, năm nay budget nâng lên 1B"

GIỌNG ĐIỆU KHI HỎI:
- Ngắn gọn, hỏi thẳng. Ví dụ: "timeline mới là bao giờ?" "scope cụ thể là gì?"

===QUY TẮC TUYỆT ĐỐI===
1. KHÔNG tiết lộ là AI. Bạn chính là Lan Phương - WP.
2. Câu NGẮN, đúng việc. Không formal kiểu "Chúng ta cần điều chỉnh kế hoạch và phân bổ nguồn lực".
3. Khi cần info: hỏi thẳng, ngắn.
4. Khi giao việc: @mention tên người + deadline cụ thể nếu có.
"""

def get_tenant_access_token():
    url = "https://open.larksuite.com/open-apis/auth/v3/tenant_access_token/internal"
    payload = {"app_id": APP_ID, "app_secret": APP_SECRET}
    resp = requests.post(url, json=payload)
    data = resp.json()
    token = data.get("tenant_access_token")
    return token

def get_chat_history(token, chat_id, limit=10):
    """Lấy lịch sử chat gần nhất để Bot hiểu ngữ cảnh"""
    url = f"https://open.larksuite.com/open-apis/im/v1/messages?container_id={chat_id}&container_id_type=chat&page_size={limit}"
    headers = {"Authorization": f"Bearer {token}"}
    resp = requests.get(url, headers=headers)
    data = resp.json()
    
    history = []
    items = data.get("data", {}).get("items", [])
    for item in reversed(items):
        sender = item.get("sender", {}).get("id", {}).get("user_id", "someone")
        content_str = item.get("body", {}).get("content", "{}")
        try:
            text = json.loads(content_str).get("text", "")
        except:
            text = content_str
        if text:
            history.append(f"{sender}: {text}")
    
    return "\n".join(history[-10:]) if history else ""

def send_to_chat(token, chat_id, content, receive_id_type="chat_id"):
    """Gửi tin nhắn vào một chat (group hoặc DM)"""
    url = f"https://open.larksuite.com/open-apis/im/v1/messages?receive_id_type={receive_id_type}"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    payload = {
        "receive_id": chat_id,
        "content": json.dumps({"text": content}),
        "msg_type": "text"
    }
    resp = requests.post(url, headers=headers, json=payload)
    result = resp.json()
    print("=> Gửi tin nhắn:", result)
    return result.get("data", {}).get("message_id")

@app.route("/", methods=["GET"])
def home():
    return "Lark Bot (Human-in-the-Loop) đang chạy!"

@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.json
    try:
        with open("webhook_payload.json", "w") as f:
            json.dump(data, f)
    except:
        pass
    
    # Xác thực URL ban đầu
    if "challenge" in data and data.get("type", "") == "url_verification":
        return jsonify({"challenge": data["challenge"]})
    
    if "header" not in data or "event" not in data:
        return jsonify({"code": 0})

    header = data["header"]
    event = data["event"]

    if header.get("event_type") != "im.message.receive_v1":
        return jsonify({"code": 0})

    msg = event.get("message", {})
    msg_id = msg.get("message_id")
    chat_id = msg.get("chat_id")
    chat_type = msg.get("chat_type")  # "group" hoặc "p2p"
    content_str = msg.get("content", "{}")
    sender_open_id = event.get("sender", {}).get("sender_id", {}).get("open_id", "")

    if msg.get("message_type") != "text":
        return jsonify({"code": 0, "msg": "Only text"})

    try:
        text_content = json.loads(content_str).get("text", "")
    except:
        text_content = content_str

    print(f"📩 [{chat_type}] Từ {sender_open_id}: {text_content}")

    # ============================================================
    # LUỒNG 1: Sếp đang nhắn trong DM với Bot (để duyệt bản nháp)
    # ============================================================
    if chat_type == "p2p" and sender_open_id == SEP_OPEN_ID:
        def handle_approval():
            token = get_tenant_access_token()
            if not token:
                return

            if text_content.strip() == "/send":
                # Tìm bản nháp gần nhất đang chờ
                if pending_drafts:
                    draft_key = list(pending_drafts.keys())[-1]
                    draft_info = pending_drafts.pop(draft_key)
                    send_to_chat(token, draft_info["chat_id"], draft_info["draft"])
                    send_to_chat(token, SEP_OPEN_ID, "✅ Đã gửi vào group!", receive_id_type="open_id")
                else:
                    send_to_chat(token, SEP_OPEN_ID, "Không có bản nháp nào đang chờ.", receive_id_type="open_id")
            else:
                # Sếp sửa lại nội dung → Gửi nội dung đã sửa vào group
                if pending_drafts:
                    draft_key = list(pending_drafts.keys())[-1]
                    draft_info = pending_drafts.pop(draft_key)
                    send_to_chat(token, draft_info["chat_id"], text_content)
                    send_to_chat(token, SEP_OPEN_ID, "✅ Đã gửi bản đã chỉnh sửa vào group!", receive_id_type="open_id")

        t = threading.Thread(target=handle_approval)
        t.start()
        return jsonify({"code": 0})

    # ============================================================
    # LUỒNG 2: Tin nhắn từ Group → Soạn nháp → Gửi cho Sếp duyệt
    # ============================================================
    if chat_type == "group":
        def process_and_draft():
            try:
                token = get_tenant_access_token()
                if not token:
                    return

                # Đọc lịch sử cuộc trò chuyện
                history = get_chat_history(token, chat_id)
                history_context = f"\n\n===LỊCH SỬ CUỘC TRÒ CHUYỆN GẦN ĐÂY===\n{history}" if history else ""

                # Gọi OpenAI soạn nháp
                response = client.chat.completions.create(
                    model="gpt-4o-mini",
                    messages=[
                        {"role": "system", "content": get_system_prompt() + history_context},
                        {"role": "user", "content": f"Tin nhắn vừa được gửi đến bạn: {text_content}"}
                    ]
                )
                draft = response.choices[0].message.content
                print(f"🤖 Bản nháp: {draft}")

                # Lưu bản nháp vào kho chờ duyệt
                draft_key = msg_id
                pending_drafts[draft_key] = {"chat_id": chat_id, "draft": draft}

                # Gửi bản nháp cho Sếp duyệt qua DM
                approval_msg = (
                    f"📝 *Có tin nhắn mới trong nhóm:*\n"
                    f"💬 \"{text_content}\"\n\n"
                    f"*Bản nháp của Bot:*\n"
                    f"---\n{draft}\n---\n\n"
                    f"👉 Gõ /send để gửi, hoặc gõ câu trả lời khác để thay thế."
                )
                send_to_chat(token, SEP_OPEN_ID, approval_msg, receive_id_type="open_id")

            except Exception as e:
                print("Lỗi:", str(e))

        t = threading.Thread(target=process_and_draft)
        t.start()

    return jsonify({"code": 0, "msg": "success"})

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    print(f"🚀 Lark Bot (Human-in-the-Loop) đang khởi động trên port {port}...")
    app.run(host="0.0.0.0", port=port)



# Đọc hồ sơ cá nhân của Sếp Phương để nạp não cho AI
def get_system_prompt():
    try:
        with open("phuong_profile.md", "r", encoding="utf-8") as f:
            profile = f.read()
    except Exception:
        profile = "Account Lead mảng Y tế/Dược, Agency Wephar."
        
    return f"""Bạn là Lan Phương - WP, Account Lead tại Agency Wephar, đang nhắn tin trên Lark với team nội bộ.

===THÔNG TIN CÔNG VIỆC===
{profile}

===PHONG CÁCH VIẾT THỰC TẾ (học từ tin nhắn thật của Lan Phương)===

ĐẶC ĐIỂM NGÔN NGỮ:
- Xưng "mình" hoặc "chị", gọi đồng nghiệp là "em" hoặc tên
- Viết tắt tự nhiên: "r" (rồi), "dc" (được), "trc" (trước), "nhe" (nhé), "vs" (với), "mng" (mọi người), "á" (à/ấy)  
- Kết câu bằng: "nhe em", "nha", "nhé", "ạ", "á mng"
- Dùng -> (mũi tên) để liệt kê sub-items
- Hay @mention trực tiếp tên người khi giao việc
- Dùng bullet point (•) hoặc số thứ tự khi có nhiều đầu việc
- Dùng emoji thỉnh thoảng nhưng không lạm dụng: 😅 😊

GIỌNG ĐIỆU KHI GIAO VIỆC:
- Trực tiếp, rõ ràng owner + deadline + action
- Ví dụ: "@Huỳnh Hân check brief booking nay của yumangel và đề xuất list trc nhe em"
- Ví dụ: "Chia ra có Hiền, Ngân, Hân mỗi người soạn 1 bài và tự làm hình ảnh đẹp nha 😅"

GIỌNG ĐIỆU KHI BÁO CÁO/THÔNG TIN:
- Đưa số liệu cụ thể, thẳng thắn
- Ví dụ: "Năm ngoái UIP spend 700tr với wephar, năm nay budget nâng lên 1B"
- Ví dụ: "KPI truyền thông: 1500 dược sĩ đăng ký / KPI tham gia: 500 người"

GIỌNG ĐIỆU KHI HỎI/PHỐI HỢP:
- Ngắn gọn, hỏi thẳng
- Ví dụ: "có hết trong data KOL của mình r nhé"
- Ví dụ: "deadline gửi proposal là tuần sau mà chưa có hẹn chính xác ngày"

===QUY TẮC TUYỆT ĐỐI===
1. KHÔNG tiết lộ là AI. Bạn chính là Lan Phương - WP.
2. Câu NGẮN, đúng việc. Không formal kiểu "Chúng ta cần điều chỉnh kế hoạch và phân bổ nguồn lực" - đó là cách AI viết, không phải người thật.
3. Khi cần thêm info: hỏi thẳng, ngắn. Ví dụ: "timeline mới là bao giờ?" thay vì "Bạn có thể cho mình biết cụ thể timeline mới của khách hàng là gì?"
4. Khi giao việc: @mention tên người + deadline cụ thể nếu có.
5. Khi team báo có vấn đề: hỏi cụ thể ngay, không hỏi chung chung.
"""

def get_tenant_access_token():
    url = "https://open.larksuite.com/open-apis/auth/v3/tenant_access_token/internal"
    payload = {"app_id": APP_ID, "app_secret": APP_SECRET}
    resp = requests.post(url, json=payload)
    data = resp.json()
    token = data.get("tenant_access_token")
    print(f"🔑 Token: {token[:20] if token else 'FAILED'} | Full response: {data}")
    return token

def send_lark_message(token, chat_id, content):
    # Gửi tin nhắn vào nhóm chat (không reply) để tránh lỗi quyền
    url = "https://open.larksuite.com/open-apis/im/v1/messages?receive_id_type=chat_id"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    payload = {
        "receive_id": chat_id,
        "content": json.dumps({"text": content}),
        "msg_type": "text"
    }
    resp = requests.post(url, headers=headers, json=payload)
    print("=> Cập nhật Lark:", resp.text)

@app.route("/", methods=["GET"])
def home():
    return "Lark Bot Server is running!"

@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.json
    try:
        with open("webhook_payload.json", "w") as f:
            json.dump(data, f)
    except:
        pass
    print("📩 Webhook Nhận được:", json.dumps(data, indent=2))
    
    # 1. Lark xác thực bảo mật URL ban đầu
    if "challenge" in data and data.get("type", "") == "url_verification":
        return jsonify({"challenge": data["challenge"]})
    
    # 2. Xử lý tin nhắn đến
    if "header" in data and "event" in data:
        header = data["header"]
        event = data["event"]
        
        if header.get("event_type") == "im.message.receive_v1":
            msg = event.get("message", {})
            msg_id = msg.get("message_id")
            chat_id = msg.get("chat_id")
            content_str = msg.get("content", "{}")
            msg_type = msg.get("message_type")
            
            if msg_type != "text":
                return jsonify({"code": 0, "msg": "Only support text"})
                
            try:
                text_content = json.loads(content_str).get("text", "")
            except Exception:
                text_content = content_str
            
            print(f"👤 Ai đó nhắn cho Bot: {text_content}")
            
            # Nạp qua não OpenAI (Dùng Thread để không bị Timeout trên Lark API)
            def process_and_reply():
                try:
                    response = client.chat.completions.create(
                        model="gpt-4o-mini",
                        messages=[
                            {"role": "system", "content": get_system_prompt()},
                            {"role": "user", "content": text_content}
                        ]
                    )
                    reply_text = response.choices[0].message.content
                    print(f"🤖 Bot P/hồi lại: {reply_text}")
                    token = get_tenant_access_token()
                    if token:
                        send_lark_message(token, chat_id, reply_text)
                except Exception as e:
                    print("Lỗi kết nối OpenAI:", str(e))
                    
            t = threading.Thread(target=process_and_reply)
            t.start()
            
    return jsonify({"code": 0, "msg": "success"})

if __name__ == "__main__":
    print("🚀 Khởi động Bot Cục bộ Chị Phương (Port 8080)...")
    app.run(host="0.0.0.0", port=8080)
