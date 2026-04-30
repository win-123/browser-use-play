"""项目内的 LLM 兼容封装。"""

from browser_use.llm.anthropic.chat import ChatAnthropic


class ChatAnthropicThinkingDisabled(ChatAnthropic):
    """为兼容默认开启 thinking 的代理服务，显式关闭 thinking。"""

    def _get_client_params_for_invoke(self):
        params = super()._get_client_params_for_invoke()
        params['thinking'] = {'type': 'disabled'}
        return params
