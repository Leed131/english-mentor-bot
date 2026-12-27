import os

from openai import AsyncOpenAI

from ai_models import question, text_model


client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))


async def generate_task(topic):
    response = await client.chat.completions.create(
        **question(text_model()),
        messages=[
            {"role": "user", "content": f"Create a short grammar or vocabulary exercise on the topic: {topic}"}
        ]
    )
    return response.choices[0].message.content.strip()
