import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AiPanel } from "@/components/admin/AiPanel";
import { AnswerText } from "@/components/ai/AnswerText";
import { ExplainPanel } from "@/components/ai/ExplainPanel";
import { ai } from "@/lib/api/ai-source";
import { baseline } from "../../fixtures";
import { renderWithClient } from "../../render";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/",
}));

describe("answer text", () => {
  it("renders paragraphs and bullets as text, never as markup", () => {
    const { container } = renderWithClient(
      <AnswerText text={"First **bold** part.\n\n- one\n- two <img src=x onerror=alert(1)>"} />,
    );
    expect(container.querySelectorAll("li")).toHaveLength(2);
    expect(container.querySelector("strong")?.textContent).toBe("bold");
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain("<img src=x onerror=alert(1)>");
  });
});

describe("explain panel", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("shows what gets sent before the first request, then the answer", async () => {
    const explain = vi.spyOn(ai, "explain");
    renderWithClient(
      <ExplainPanel
        scanId="scan_14"
        input={baseline}
        lens="cost"
        address="aws_db_instance.main"
        org="atlas-team"
      />,
    );
    await userEvent.click(await screen.findByRole("button", { name: "Explain the cost view" }));
    expect(await screen.findByText(/this is exactly what goes to Ollama/)).toBeInTheDocument();
    expect(screen.getByText("What gets sent")).toBeInTheDocument();
    expect(explain).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    const answer = await screen.findByLabelText("Explanation of the Cost view", undefined, {
      timeout: 4000,
    });
    expect(within(answer).getByText(/The monthly total is led by/)).toBeInTheDocument();
    expect(within(answer).getByText(/never changes the estimate/)).toBeInTheDocument();
    expect(explain).toHaveBeenCalledTimes(1);
    expect(explain.mock.calls[0]?.[1]).toMatchObject({ topic: "cost" });
    // Once seen, the next request goes straight out.
    await userEvent.click(screen.getByRole("button", { name: "Explain this resource" }));
    expect(
      await screen.findByLabelText("Explanation of aws_db_instance.main", undefined, {
        timeout: 4000,
      }),
    ).toBeInTheDocument();
    expect(explain).toHaveBeenCalledTimes(2);
    explain.mockRestore();
  });

  it("sends a typed question", async () => {
    window.localStorage.setItem("sw.ai.previewed", "ollama:llama3.1:8b");
    const explain = vi.spyOn(ai, "explain");
    renderWithClient(
      <ExplainPanel
        scanId="scan_14"
        input={baseline}
        lens="load"
        address={null}
        org="atlas-team"
      />,
    );
    await userEvent.type(await screen.findByLabelText("Ask about this scan"), "Why unpriced?");
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(
      await screen.findByLabelText("Explanation of your question", undefined, { timeout: 4000 }),
    ).toBeInTheDocument();
    expect(explain.mock.calls[0]?.[1]).toMatchObject({
      topic: "question",
      question: "Why unpriced?",
    });
    explain.mockRestore();
  });

  it("says how to turn it on when it is off", async () => {
    const status = vi.spyOn(ai, "status").mockResolvedValue({
      available: false,
      reason: "org_off",
      message: "AI explanations are off for this organisation.",
      provider: "ollama",
      provider_label: "Ollama",
      model: "llama3.1:8b",
      egress_host: "ollama",
      can_enable_org: true,
    });
    renderWithClient(
      <ExplainPanel
        scanId="scan_14"
        input={baseline}
        lens="load"
        address={null}
        org="atlas-team"
      />,
    );
    expect(await screen.findByText(/off for this organisation/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /organisation.s settings/ })).toHaveAttribute(
      "href",
      "/atlas-team/settings",
    );
    expect(screen.queryByRole("button", { name: /Explain/ })).toBeNull();
    status.mockRestore();
  });
});

describe("admin AI settings", () => {
  it("shows the provider, loads models and sends a test prompt", async () => {
    renderWithClient(<AiPanel />);
    expect(await screen.findByLabelText("Provider")).toHaveValue("ollama");
    expect(screen.getByLabelText("Ollama base URL")).toHaveValue("http://ollama:11434");
    await userEvent.click(screen.getByRole("button", { name: "Load models" }));
    expect(await screen.findByText(/3 models from Ollama/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Send test prompt" }));
    expect(await screen.findByText(/Stackweight can reach this model/)).toBeInTheDocument();
  });

  it("asks for a key for a hosted provider and saves only the changes", async () => {
    const save = vi.spyOn(ai, "saveSettings");
    renderWithClient(<AiPanel />);
    await userEvent.selectOptions(await screen.findByLabelText("Provider"), "openai");
    const key = screen.getByLabelText("API key");
    expect(key).toHaveAttribute("type", "password");
    await userEvent.type(key, "sk-test-WXYZ");
    await userEvent.type(screen.getByLabelText("Model"), "gpt-4.1-mini");
    await userEvent.click(screen.getByRole("button", { name: "Save AI settings" }));
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(save).toHaveBeenCalledWith({
      provider: "openai",
      model: "gpt-4.1-mini",
      api_key: "sk-test-WXYZ",
    });
    expect(screen.getByLabelText("API key")).toHaveValue("");
    expect(await screen.findByText(/A key ending in WXYZ is saved/)).toBeInTheDocument();
    save.mockRestore();
  });
});
