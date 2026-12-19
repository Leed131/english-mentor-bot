import os

from openai import AsyncOpenAI

from openai_models import complete, text_model


client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))


async def generate_task(topic):
    response = await complete(
        client,
        model=text_model(),
        messages=[
            {"role": "user", "content": f"Create a short grammar or vocabulary exercise on the topic: {topic}"}
        ]
    )
    return response.choices[0].message.content.strip()
