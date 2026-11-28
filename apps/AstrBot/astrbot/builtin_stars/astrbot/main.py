import copy
from sys import maxsize

import astrbot.api.message_components as Comp
from astrbot.api import star
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.provider import LLMResponse
from astrbot.core import logger
from astrbot.core.message.message_event_result import MessageChain
from astrbot.core.platform.message_type import MessageType
from astrbot.core.utils.session_waiter import (
    SessionController,
    session_waiter,
)

class Main(star.Star):
    def __init__(self, context: star.Context) -> None:
        self.context = context

    @filter.event_message_type(filter.EventMessageType.ALL, priority=maxsize - 1)
    async def handle_empty_mention(self, event: AstrMessageEvent):
        """处理只有一个 @ 或仅有唤醒前缀的消息，并等待用户下一条内容。"""
        try:
            messages = event.get_messages()
            cfg = self.context.get_config(umo=event.unified_msg_origin)
            p_settings = cfg["platform_settings"]
            wake_prefix = cfg.get("wake_prefix", [])
            if len(messages) != 1:
                return

            is_empty_mention = (
                isinstance(messages[0], Comp.At)
                and str(messages[0].qq) == str(event.get_self_id())
                and p_settings.get("empty_mention_waiting", True)
            )
            is_wake_prefix_only = (
                isinstance(messages[0], Comp.Plain)
                and messages[0].text.strip() in wake_prefix
            )

            if not (is_empty_mention or is_wake_prefix_only):
                return

            if p_settings.get("empty_mention_waiting_need_reply", True):
                try:
                    curr_cid = await self.context.conversation_manager.get_curr_conversation_id(
                        event.unified_msg_origin,
                    )
                    conversation = None

                    if curr_cid:
                        conversation = (
                            await self.context.conversation_manager.get_conversation(
                                event.unified_msg_origin,
                                curr_cid,
                            )
                        )
                    else:
                        curr_cid = (
                            await self.context.conversation_manager.new_conversation(
                                event.unified_msg_origin,
                                platform_id=event.get_platform_id(),
                            )
                        )

                    yield event.request_llm(
                        prompt=(
                            "注意，你正在社交媒体上中与用户进行聊天，用户只是通过@来唤醒你，但并未在这条消息中输入内容，他可能会在接下来一条发送他想发送的内容。"
                            "你友好地询问用户想要聊些什么或者需要什么帮助，回复要符合人设，不要太过机械化。"
                            "请注意，你仅需要输出要回复用户的内容，不要输出其他任何东西"
                        ),
                        session_id=curr_cid,
                        contexts=[],
                        system_prompt="",
                        conversation=conversation,
                    )
                except Exception as e:
                    logger.error(f"LLM response failed: {e!s}")
                    yield event.plain_result("想要问什么呢？😄")

            @session_waiter(60)
            async def empty_mention_waiter(
                controller: SessionController,
                event: AstrMessageEvent,
            ) -> None:
                if not event.message_str or not event.message_str.strip():
                    return
                event.message_obj.message.insert(
                    0,
                    Comp.At(qq=event.get_self_id(), name=event.get_self_id()),
                )
                new_event = copy.copy(event)
                self.context.get_event_queue().put_nowait(new_event)
                event.stop_event()
                controller.stop()

            try:
                await empty_mention_waiter(event)
            except TimeoutError:
                pass
            except Exception as e:
                yield event.plain_result("发生错误，请联系管理员: " + str(e))
            finally:
                event.stop_event()
        except Exception as e:
            logger.error("handle_empty_mention error: " + str(e))

    @filter.event_message_type(
        filter.EventMessageType.GROUP_MESSAGE,
        priority=maxsize - 2,
    )
    async def persist_group_message(self, event: AstrMessageEvent) -> None:
        """Persist an incoming message for an enabled group session.

        Args:
            event: Current platform message event.
        """
        if (
            event.get_message_type() != MessageType.GROUP_MESSAGE
            or event.get_platform_name() == "webchat"
        ):
            return

        settings = self.context.get_config(umo=event.unified_msg_origin).get(
            "provider_ltm_settings",
            {},
        )
        if not settings.get("group_message_history_enable", False):
            return

        try:
            max_messages = max(
                1,
                int(settings.get("group_message_history_max_cnt", 700)),
            )
        except (TypeError, ValueError):
            max_messages = 700

        try:
            history = await self.context.message_history_manager.insert_message_chain(
                platform_id=event.get_platform_id(),
                user_id=event.unified_msg_origin,
                message_chain=MessageChain(chain=list(event.get_messages())),
                role="user",
                sender_id=event.get_sender_id(),
                sender_name=event.get_sender_name(),
                max_messages=max_messages,
            )
            if history and history.id is not None:
                event.set_extra("_current_platform_message_history_id", history.id)
        except Exception:
            logger.exception("Failed to persist an incoming group message.")

    @filter.on_llm_response()
    async def persist_llm_response(
        self,
        event: AstrMessageEvent,
        response: LLMResponse,
    ) -> None:
        """Persist the final LLM response for an enabled group session.

        Args:
            event: Current platform message event.
            response: Complete response produced when the agent finishes.
        """
        if (
            event.get_message_type() != MessageType.GROUP_MESSAGE
            or event.get_platform_name() == "webchat"
        ):
            return

        settings = self.context.get_config(umo=event.unified_msg_origin).get(
            "provider_ltm_settings",
            {},
        )
        if not settings.get("group_message_history_enable", False):
            return

        chain = response.result_chain
        if not chain and response.completion_text:
            chain = MessageChain().message(response.completion_text)
        if not chain or not chain.chain:
            return

        try:
            max_messages = max(
                1,
                int(settings.get("group_message_history_max_cnt", 700)),
            )
        except (TypeError, ValueError):
            max_messages = 700

        try:
            await self.context.message_history_manager.insert_message_chain(
                platform_id=event.get_platform_id(),
                user_id=event.unified_msg_origin,
                message_chain=chain,
                role="bot",
                sender_id=event.get_self_id() or "bot",
                sender_name="bot",
                max_messages=max_messages,
            )
        except Exception:
            logger.exception("Failed to persist an outgoing group message.")

