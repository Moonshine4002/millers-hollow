import ast
import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any, TypeVar
from uuid import UUID

import yaml
from jsonpatch import JsonPatchWithAppend
from litellm import Router
from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic_core import from_json

from millers_hollow.core.bus import Output, OutputBus

BaseModelT = TypeVar('BaseModelT', bound=BaseModel)


class LLM:
    def __init__(self) -> None:
        self.config = self.load_config()
        self.router = Router(self.config['model_list'])

    def restart(self) -> None:
        pass

    @staticmethod
    def load_config(path: Path = Path('config.yaml')) -> dict:
        with path.open(encoding='utf-8') as f:
            return yaml.safe_load(f)

    async def chat(
        self, model: str, prompt: str, action: type[BaseModel]
    ) -> AsyncGenerator[tuple[str, str], Any]:
        response = await self.router.acompletion(
            model,
            [{'role': 'user', 'content': prompt}],
            stream=True,
            response_format=action,
        )
        async for chunk in response:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            reasoning = getattr(delta, 'reasoning_content', None)
            content = getattr(delta, 'content', None)
            if reasoning:
                pass  # TODO: support reasoning output
            if content:
                yield 'content', content

    async def consumer(
        self,
        model: str,
        prompt: str,
        action: type[BaseModelT],
        bus: OutputBus,
        speaker: UUID | None,
    ) -> BaseModelT:
        content_buffer = ''
        content_partial: dict[str, Any] = {}
        async for _, chunk in self.chat(model, prompt, action):
            current_buffer = content_buffer + chunk
            current_partial = from_json(
                current_buffer,
                allow_partial='trailing-strings',
            )
            patches = JsonPatchWithAppend.from_diff(
                content_partial, current_partial
            ).patch
            content_buffer = current_buffer
            content_partial = current_partial
            for patch in sorted(patches, key=lambda p: p['op'] != 'append'):
                name = patch['path'].lstrip('/')  # TODO: support recursion
                bus.publish(
                    Output('content', patch['value'], True, False, True, name, speaker)
                )
        if not content_buffer:
            raise ValueError('LLM returned empty content')
        bus.publish(Output('content', content_buffer, True, True, speaker=speaker))
        return action.model_validate_json(content_buffer)


# debug
async def input_chat(
    action: type[BaseModelT], bus: OutputBus, speaker: UUID | None
) -> BaseModelT:
    data: dict[str, Any] = {}
    for name, field in action.model_fields.items():
        annotation = field.annotation
        if annotation is None:
            raise TypeError(f'missing annotation for field {name}')
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            data[name] = await input_chat(annotation, bus, speaker)
            continue
        adapter = TypeAdapter(annotation)
        while True:
            await bus.flush()
            raw = await asyncio.to_thread(input, f'{name} ({annotation.__name__}): ')
            try:
                value = raw if annotation is str else ast.literal_eval(raw)
                data[name] = adapter.validate_python(value)
            except (ValueError, SyntaxError, ValidationError) as e:
                print(f'invalid input: {e}')
            else:
                bus.publish(
                    Output(
                        'content', repr(data[name]), True, False, True, name, speaker
                    )
                )  # TODO: support recursion
                break
    bus.publish(Output('content', repr(data), True, True, speaker=speaker))
    return action.model_validate(data)
