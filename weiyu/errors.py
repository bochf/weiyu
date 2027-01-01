"""面向用户的错误。message 会原样显示在网页上，所以必须是中文、说清楚怎么办。"""


class AnalysisError(Exception):
    """分析无法完成。status 是返回给前端的 HTTP 状态码。"""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.message = message
        self.status = status


class ApiError(Exception):
    """接口层的错误（参数不对、没登录、限流等），message 原样显示给用户。"""

    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.message = message
        self.status = status
