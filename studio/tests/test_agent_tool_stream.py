import json
import unittest
from io import BytesIO
from time import monotonic
from unittest.mock import patch

import agent_chat


def streamed_calls(*deltas):
    events = [{"choices": [{"delta": {"tool_calls": calls}}]} for calls in deltas]
    stream = BytesIO(b"".join(
        b"data: " + json.dumps(event).encode() + b"\n\n" for event in events
    ) + b"data: [DONE]\n\n")
    return agent_chat._read_stream(stream, monotonic() + 10, lambda _: None)["tool_calls"]


class ToolStreamTests(unittest.TestCase):
    def test_attachment_prompt_is_the_last_user_message(self):
        prompt = "identify the specie from the pictures"
        images = [
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,fixture{index}"}}
            for index in range(3)
        ]
        with patch.object(agent_chat, "_completion", return_value={"content": "Species uncertain."}) as complete:
            answer, _ = agent_chat.respond(
                project_id="fixture", project_name="Fixture", provider="gemini", model="fixture",
                key="fixture", system_prompt="", recent=[], prompt=prompt, turn_id="fixture",
                enabled_tools=[], attached_images=images,
            )
        self.assertEqual(answer, "Species uncertain.")
        messages, tools = complete.call_args.args[3:5]
        self.assertEqual(tools, [])
        self.assertEqual(messages[-1], {"role": "user", "content": [{"type": "text", "text": prompt}, *images]})

    def test_image_only_gemini_retries_an_unsolicited_streamed_tool_call(self):
        image = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,fixture"}}
        prompt = "identify the specie from the pictures"
        stream = BytesIO(
            b'data: {"choices":[{"delta":{"content":"Checking tools"}}]}\n\n'
            b'data: {"choices":[{"delta":{"tool_calls":[{"id":"unexpected"}]}}]}\n\n'
        )
        stream.headers = {"Content-Type": "text/event-stream"}
        fallback = BytesIO(b'{"choices":[{"message":{"content":"Species uncertain."}}]}')
        updates = []
        with patch.object(agent_chat._opener, "open", side_effect=[stream, fallback]) as open_response:
            with patch.object(agent_chat.ProjectTools, "call") as call, self.assertLogs("agent_chat", "WARNING"):
                answer, _ = agent_chat.respond(
                    project_id="fixture", project_name="Fixture", provider="gemini", model="fixture",
                    key="fixture", system_prompt="", recent=[], prompt=prompt, turn_id="fixture",
                    enabled_tools=[], attached_images=[image], on_text=updates.append,
                )
        first, retry = [json.loads(item.args[0].data) for item in open_response.call_args_list]
        self.assertTrue(first.pop("stream"))
        self.assertEqual(first, retry)
        self.assertEqual(retry["tool_choice"], "none")
        self.assertNotIn("tools", retry)
        self.assertEqual(retry["messages"][-1]["content"], [{"type": "text", "text": prompt}, image])
        self.assertEqual(updates, ["Checking tools", ""])
        self.assertEqual(answer, "Species uncertain.")
        call.assert_not_called()

    def test_image_only_retry_is_bounded_by_the_model_round_limit(self):
        image = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,fixture"}}
        for round_limit, expected_calls in ((1, 1), (5, 2)):
            with self.subTest(round_limit=round_limit):
                with patch.object(agent_chat, "_completion", return_value={"tool_calls": [{}]}) as complete:
                    with self.assertLogs("agent_chat", "WARNING"):
                        with self.assertRaisesRegex(agent_chat.ProviderProblem, "instead of answering from the attached images"):
                            agent_chat.respond(
                                project_id="fixture", project_name="Fixture", provider="gemini", model="fixture",
                                key="fixture", system_prompt="", recent=[], prompt="Identify", turn_id="fixture",
                                enabled_tools=[], attached_images=[image], round_limit=round_limit,
                            )
                self.assertEqual(complete.call_count, expected_calls)

    def test_gemini_calls_without_unique_indices_preserve_ids_and_signature(self):
        first = {
            "id": "call_1", "type": "function",
            "function": {"name": "motion_intervals", "arguments": '{"video_id":"one"}'},
            "extra_content": {"google": {"thought_signature": "fixture-signature"}},
        }
        second = {
            "id": "call_2", "type": "function",
            "function": {"name": "motion_intervals", "arguments": '{"video_id":"two"}'},
        }
        for index_fields in ({}, {"index": 0}):
            with self.subTest(index_fields=index_fields):
                result = streamed_calls([{**first, **index_fields}], [{**second, **index_fields}])
                self.assertEqual(result, [first, second])

    def test_openai_resolves_interleaved_fragments_in_index_order(self):
        result = streamed_calls(
            [{"index": 1, "id": "call_2", "function": {"name": "motion_intervals"}}],
            [{"index": 0, "id": "call_1", "function": {"name": "list_videos"}}],
            [{"index": 1, "function": {"arguments": '{"video_id":'}}],
            [{"index": 0, "function": {"arguments": "{}"}}],
            [{"index": 1, "function": {"arguments": '"one"}'}}],
        )
        self.assertEqual([call["id"] for call in result], ["call_1", "call_2"])
        self.assertEqual([json.loads(call["function"]["arguments"]) for call in result], [{}, {"video_id": "one"}])

    def test_unavailable_call_is_kept_out_of_provider_history(self):
        tool_call = {"id": "call_1", "function": {"name": "missing_tool", "arguments": "{}"}}
        with patch.object(agent_chat, "_completion", side_effect=[
            {"tool_calls": [tool_call]}, {"content": "I can answer without that tool."}
        ]) as complete, patch.object(agent_chat.ProjectTools, "call") as call:
            with self.assertLogs("agent_chat", "WARNING"):
                answer, _ = agent_chat.respond(
                    project_id="fixture", project_name="Fixture", provider="gemini", model="fixture",
                    key="fixture", system_prompt="", recent=[], prompt="Check the videos.", turn_id="fixture",
                )
        self.assertEqual(answer, "I can answer without that tool.")
        call.assert_not_called()
        self.assertFalse(any("tool_calls" in message for message in complete.call_args.args[3]))
