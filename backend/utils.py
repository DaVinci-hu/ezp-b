import dashscope
import json
import re
import os
from dotenv import load_dotenv

# 加载 .env 文件中的环境变量
load_dotenv()

# 从环境变量读取通义千问API密钥，并增加校验
ALIYUN_API_KEY = os.getenv("ALIYUN_API_KEY")
if not ALIYUN_API_KEY:
    raise RuntimeError("❌ 未找到ALIYUN_API_KEY环境变量，请检查.env文件是否存在且配置正确")

# 全局配置通义千问API密钥
dashscope.api_key = ALIYUN_API_KEY
# 启动时打印密钥首尾，方便校验（不会泄露完整密钥）
print(f"✅ 已加载阿里云API密钥：{ALIYUN_API_KEY[:5]}...{ALIYUN_API_KEY[-5:]}")


def call_qwen(prompt: str) -> dict:
    """
    统一调用通义千问，返回解析后的JSON字典
    所有文本/网址/图片检测最终都复用这个函数
    JSON解析容错、全链路日志、异常捕获
    """
    print(f"[AI调用开始] 输入提示词长度：{len(prompt)}")

    try:
        response = dashscope.Generation.call(
            model="qwen-turbo",
            prompt=prompt,
            temperature=0.15,
            max_tokens=1000,
            result_format="message",
            timeout=15
        )

        if response.status_code == 200:
            ai_text = response.output.choices[0].message.content.strip()
            print(f"[AI调用成功] 返回内容前200字：{ai_text[:200]}...")

            # 用正则提取JSON，防止大模型加了多余文字
            try:
                json_match = re.search(r'\{.*\}', ai_text, re.DOTALL)
                if json_match:
                    return json.loads(json_match.group())
                else:
                    raise json.JSONDecodeError("未找到有效JSON", ai_text, 0)
            except json.JSONDecodeError as e:
                print(f"[AI解析失败] 原始内容：{ai_text}")
                print(f"[AI解析失败] 错误原因：{str(e)}")
                return {
                    "risk_level": "unknown",
                    "risk_points": ["AI返回格式异常"],
                    "suggestion": "检测失败，请稍后重试"
                }
        else:
            print(f"[AI调用失败] 状态码：{response.status_code}")
            print(f"[AI调用失败] 错误信息：{response.message}")
            return {
                "risk_level": "error",
                "risk_points": [f"API调用失败：{response.message}"],
                "suggestion": "服务器暂时不可用，请稍后重试"
            }

    except Exception as e:
        print(f"[AI系统错误] 异常类型：{type(e).__name__}")
        print(f"[AI系统错误] 错误信息：{str(e)}")
        # 返回友好的错误提示
        return {
            "risk_level": "error",
            "risk_points": [f"系统错误：{str(e)}"],
            "suggestion": "服务器异常，请联系管理员"
        }
