import os

from openai import AsyncOpenAI

from openai_models import complete, text_model


client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))


async def improve_style(text):
    response = await complete(
        client,
        model=text_model(),
        messages=[{"role": "user", "content": f"Improve the style of the following sentence:\n{text}"}]
    )
    return response.choices[0].message.content.strip()
