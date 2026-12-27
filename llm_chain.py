import os

from openai import AsyncOpenAI

from ai_models import question, text_model


client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))


async def run_chain(prompt):
    response = await client.chat.completions.create(
        **question(text_model()),
        messages=[{"role": "user", "content": prompt}]
    )
    return response.choices[0].message.content.strip()
