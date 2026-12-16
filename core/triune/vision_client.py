"""
真我系统深度寄生 · 视觉模型客户端
接入 deepseek-v4-flash-vision-exp（mlxz 端点），用于屏幕截图、图像识别、鼠标目标定位等视觉任务。

三我协商体系中的视觉感知层：
- 自我（视觉）：分析图像内容，生成视觉描述
- 极我（视觉）：攻击视觉推断，找出盲点与风险
- 真我（视觉）：对视觉结论做最终裁决

依赖：requests，Pillow（可选，用于图像预处理）

安装依赖：
    pip install requests
    pip install Pillow  # 可选
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

try:
    import requests
    REQUESTS_AVAILABLE = True
except ImportError:
    REQUESTS_AVAILABLE = False

try:
    from PIL import Image
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

# 读取环境配置
# 默认不预置任何服务商端点：使用者自行填 VISION_BASE_URL。
VISION_BASE_URL = os.environ.get("VISION_BASE_URL", "")
VISION_API_KEY = os.environ.get("VISION_API_KEY", "")
VISION_MODEL = os.environ.get("VISION_MODEL", "deepseek-v4-flash-vision-exp")
REQUEST_TIMEOUT = int(os.environ.get("REQUEST_TIMEOUT", "180"))


class VisionClient:
    """视觉模型客户端，封装 deepseek-v4-flash-vision-exp 的调用。"""

    def __init__(
        self,
        base_url: str = VISION_BASE_URL,
        api_key: str = VISION_API_KEY,
        model: str = VISION_MODEL,
        timeout: int = REQUEST_TIMEOUT,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.last_request_time: Optional[float] = None

    def _encode_image(self, image_path: Union[str, Path]) -> str:
        """将图像文件编码为 Base64 字符串。"""
        image_path = Path(image_path)
        if not image_path.exists():
            raise FileNotFoundError(f"图像文件不存在：{image_path}")

        # 可选：使用 Pillow 调整图像大小，减少传输量
        if PIL_AVAILABLE:
            try:
                with Image.open(image_path) as img:
                    # 限制最大边长为 2048 像素
                    max_dim = 2048
                    if max(img.size) > max_dim:
                        ratio = max_dim / max(img.size)
                        new_size = (int(img.width * ratio), int(img.height * ratio))
                        img = img.resize(new_size, Image.LANCZOS)
                    # 转换为 RGB 模式
                    if img.mode != "RGB":
                        img = img.convert("RGB")
                    # 保存到内存并编码
                    import io
                    buffer = io.BytesIO()
                    img.save(buffer, format="PNG", optimize=True)
                    return base64.b64encode(buffer.getvalue()).decode("utf-8")
            except Exception:
                # 如果 Pillow 处理失败，回退到直接读取文件
                pass

        # 直接读取文件并编码
        with open(image_path, "rb") as f:
            return base64.b64encode(f.read()).decode("utf-8")

    def analyze_image(
        self,
        image_path: Union[str, Path],
        prompt: str,
        max_tokens: int = 4096,
        temperature: float = 0.3,
    ) -> Dict[str, Any]:
        """
        分析图像内容。
        
        Args:
            image_path: 图像文件路径
            prompt: 分析提示词
            max_tokens: 最大输出长度
            temperature: 采样温度
        
        Returns:
            模型响应字典
        """
        if not REQUESTS_AVAILABLE:
            raise RuntimeError("requests 库未安装，无法调用视觉模型")

        image_b64 = self._encode_image(image_path)
        self.last_request_time = time.time()

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/png;base64,{image_b64}",
                                "detail": "high",
                            },
                        },
                    ],
                }
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }

        url = f"{self.base_url}/chat/completions"
        try:
            response = requests.post(
                url,
                headers=headers,
                json=payload,
                timeout=self.timeout,
            )
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            return {
                "error": str(e),
                "status": "failed",
                "model": self.model,
            }

    def analyze_image_bytes(
        self,
        image_bytes: bytes,
        prompt: str,
        max_tokens: int = 4096,
        temperature: float = 0.3,
    ) -> Dict[str, Any]:
        """
        分析图像字节数据。
        
        Args:
            image_bytes: 图像二进制数据
            prompt: 分析提示词
            max_tokens: 最大输出长度
            temperature: 采样温度
        
        Returns:
            模型响应字典
        """
        if not REQUESTS_AVAILABLE:
            raise RuntimeError("requests 库未安装，无法调用视觉模型")

        image_b64 = base64.b64encode(image_bytes).decode("utf-8")
        self.last_request_time = time.time()

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/png;base64,{image_b64}",
                                "detail": "high",
                            },
                        },
                    ],
                }
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }

        url = f"{self.base_url}/chat/completions"
        try:
            response = requests.post(
                url,
                headers=headers,
                json=payload,
                timeout=self.timeout,
            )
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            return {
                "error": str(e),
                "status": "failed",
                "model": self.model,
            }

    def analyze_screenshot(
        self,
        screenshot_path: Union[str, Path],
        task_description: str,
        context: str = "",
    ) -> Dict[str, Any]:
        """
        分析屏幕截图，用于鼠标目标定位。
        
        Args:
            screenshot_path: 截图文件路径
            task_description: 任务描述（如"找到提交按钮"）
            context: 背景信息
        
        Returns:
            包含目标位置描述的字典
        """
        prompt = f"""
你是视觉感知层的 AI 助手。请分析屏幕截图，帮助完成以下任务：

【任务描述】{task_description}
【背景信息】{context or '无'}

请输出：
1. 目标元素的位置描述（如屏幕中心、左上角等）
2. 目标元素的视觉特征（颜色、形状、文字等）
3. 建议的鼠标操作（移动到哪里、点击什么）
4. 置信度（0-1）

请以结构化形式输出，每行一项。
"""
        return self.analyze_image(screenshot_path, prompt)

    def health(self) -> Dict[str, Any]:
        """健康检查：验证视觉模型通道是否可用。"""
        if not REQUESTS_AVAILABLE:
            return {"ok": False, "error": "requests 库未安装"}

        # 创建一个简单的测试图像（1x1 像素 PNG）
        import io
        buffer = io.BytesIO()
        try:
            from PIL import Image
            img = Image.new("RGB", (1, 1), color="red")
            img.save(buffer, format="PNG")
            test_image_b64 = base64.b64encode(buffer.getvalue()).decode("utf-8")
        except ImportError:
            test_image_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde").decode("utf-8")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "这是一个测试图像，请确认你能看到它。"},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/png;base64,{test_image_b64}",
                                "detail": "low",
                            },
                        },
                    ],
                }
            ],
            "max_tokens": 100,
            "temperature": 0.1,
        }

        url = f"{self.base_url}/chat/completions"
        try:
            t0 = time.time()
            response = requests.post(
                url,
                headers=headers,
                json=payload,
                timeout=self.timeout,
            )
            response.raise_for_status()
            elapsed = round(time.time() - t0, 2)
            return {
                "ok": True,
                "model": self.model,
                "elapsed_s": elapsed,
                "endpoint": f"{self.base_url}/chat/completions",
            }
        except Exception as e:
            return {
                "ok": False,
                "error": str(e),
                "model": self.model,
                "endpoint": f"{self.base_url}/chat/completions",
            }


# 全局单例
_vision_client: Optional[VisionClient] = None


def get_vision_client() -> VisionClient:
    """获取视觉客户端单例。"""
    global _vision_client
    if _vision_client is None:
        _vision_client = VisionClient()
    return _vision_client


def analyze_image(image_path: Union[str, Path], prompt: str) -> Dict[str, Any]:
    """便捷函数：分析图像。"""
    client = get_vision_client()
    return client.analyze_image(image_path, prompt)


def health() -> Dict[str, Any]:
    """便捷函数：视觉模型健康检查。"""
    client = get_vision_client()
    return client.health()


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="视觉模型客户端")
    ap.add_argument("--health", action="store_true", help="健康检查")
    ap.add_argument("--image", help="图像文件路径")
    ap.add_argument("--prompt", default="请描述这张图像的内容", help="分析提示词")
    args = ap.parse_args()

    client = get_vision_client()

    if args.health:
        result = client.health()
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.image:
        result = client.analyze_image(args.image, args.prompt)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        ap.print_help()
