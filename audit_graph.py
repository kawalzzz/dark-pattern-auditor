from dotenv import load_dotenv
from langchain_groq import ChatGroq
from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings
from langchain_chroma import Chroma
from pydantic import BaseModel, Field
from typing import Literal, TypedDict
from langgraph.graph import StateGraph, START, END

load_dotenv()

# ---------- Models ----------
groq_llm = ChatGroq(model="openai/gpt-oss-120b", temperature=0)
gemini_llm = ChatGoogleGenerativeAI(model="gemini-3.5-flash-lite", temperature=0)
embeddings = GoogleGenerativeAIEmbeddings(model="gemini-embedding-001")

vectorstore = Chroma(persist_directory="chroma_db", embedding_function=embeddings)


class Verdict(BaseModel):
    is_dark_pattern: bool = Field(description="True if the text is a possible dark pattern, False if it is normal text")
    pattern_name: str = Field(description="Exact name of the matching pattern from the rules, or None")
    severity: Literal["none", "low", "medium", "high", "critical"] = Field(description="How serious the problem is")
    reason: str = Field(description="One or two simple sentences explaining the verdict")
    advice: str = Field(description="One simple sentence telling the shopper what to do or check")

judge = gemini_llm.with_structured_output(Verdict).with_fallbacks([groq_llm.with_structured_output(Verdict)])
llm = gemini_llm.with_fallbacks([groq_llm])


# ---------- The shared state ----------
class AuditState(TypedDict):
    text: str
    elements: list
    results: list
    flagged_count: int
    risk_score: int
    summary: str


severity_rank = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}


# ---------- The steps ----------
def split_node(state):
    elements = []
    for line in state["text"].split("\n"):
        line = line.strip()
        if line != "":
            elements.append(line)
    elements = elements[:15]    # check only the first 15 lines (protects the free limits)
    return {"elements": elements}


def judge_node(state):
    results = []
    flagged = 0
    highest = 0

    for element in state["elements"]:

        rules_found = vectorstore.similarity_search(element, k=3)
        rules_text = ""
        for r in rules_found:
            rules_text = rules_text + r.page_content + "\n\n"

        prompt = f"""You are an auditor of online shopping screens in India.
Use ONLY the dark pattern rules given below.

RULES:
{rules_text}

TEXT TO CHECK:
{element}

Instructions:
- Decide if the text is a possible dark pattern according to the rules above.
- If the text matches the "Not this pattern" line of a rule, it is NOT a dark pattern.
- If it is normal shopping text, answer is_dark_pattern=False, pattern_name=None and severity=none.
- You can only see this text, not the real page, so say "possible" and tell the shopper what to verify when needed.
- Use simple words."""

        verdict = judge.invoke(prompt)

        results.append({
            "text": element,
            "is_dark_pattern": verdict.is_dark_pattern,
            "pattern_name": verdict.pattern_name,
            "severity": verdict.severity,
            "reason": verdict.reason,
            "advice": verdict.advice,
        })

        if verdict.is_dark_pattern:
            flagged = flagged + 1
            rank = severity_rank[verdict.severity]
            if rank > highest:
                highest = rank

    return {"results": results, "flagged_count": flagged, "risk_score": highest * 25}


def report_node(state):
    flagged_text = ""
    for item in state["results"]:
        if item["is_dark_pattern"]:
            flagged_text = flagged_text + "- " + item["text"] + " -> " + str(item["pattern_name"]) + " (" + item["severity"] + "): " + item["reason"] + "\n"

    prompt = f"""Write a short audit summary for an online shopper, in simple words, in 3 to 4 sentences.
Mention the most serious problem first. Do not use bullet points.
You only see pasted text, so use careful words like "possible" or "may", and never say that anything is fake or that the store is lying.
The risk score is {state["risk_score"]} out of 100.

Flagged items:
{flagged_text}"""

    reply = llm.invoke(prompt).content

    if isinstance(reply, list):
        summary = ""
        for block in reply:
            if block["type"] == "text":
                summary = summary + block["text"]
    else:
        summary = reply

    return {"summary": summary}


def clean_node(state):
    return {"summary": "No dark patterns were detected in the text you pasted. Note: this check sees only the text, not the full page."}


def route_after_judge(state):
    if state["flagged_count"] > 0:
        return "report"
    else:
        return "clean"


# ---------- Connect the steps ----------
graph = StateGraph(AuditState)

graph.add_node("split", split_node)
graph.add_node("judge", judge_node)
graph.add_node("report", report_node)
graph.add_node("clean", clean_node)

graph.add_edge(START, "split")
graph.add_edge("split", "judge")
graph.add_conditional_edges("judge", route_after_judge, {"report": "report", "clean": "clean"})
graph.add_edge("report", END)
graph.add_edge("clean", END)

audit_app = graph.compile()   