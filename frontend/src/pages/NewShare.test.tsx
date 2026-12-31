// Einrichtungshilfe für eine neue Share (Konzept 10.3, ab v1.0.0).
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { installFakeApi } from "@/test/fakeApi";

import { App } from "../App";

async function openCard() {
  installFakeApi({ authenticated: true });
  const user = userEvent.setup();
  render(<App />);
  await screen.findByTestId("checked-at");
  await user.click(screen.getByRole("button", { name: "Einstellungen" }));
  const card = await screen.findByTestId("settings-new-share");
  return { user, card, input: within(card).getByLabelText("Name der Share") };
}

describe("new share", () => {
  it("shows the three lines in the order of the guide and sends nothing", async () => {
    const { user, card, input } = await openCard();
    expect(within(card).queryByTestId("new-share-lines")).toBeNull();
    const calls = vi.mocked(fetch).mock.calls.length;
    await user.type(input, "isos");
    const items = within(within(card).getByTestId("new-share-lines")).getAllByRole("listitem");
    expect(items.map((item) => item.querySelector("code")?.textContent)).toEqual([
      "mirror isos",
      "dataset isos",
      "    - isos",
    ]);
    expect(vi.mocked(fetch).mock.calls.length).toBe(calls);
  });

  it("copies one line and says so", async () => {
    const { user, card, input } = await openCard();
    await user.type(input, "isos");
    await user.click(
      within(card).getByRole("button", {
        name: "Zeile für /boot/config/twinraid/mirror.conf kopieren",
      }),
    );
    expect(await navigator.clipboard.readText()).toBe("mirror isos");
    expect(within(card).getByText("Kopiert")).toBeInTheDocument();
  });

  it("explains how to go on when the clipboard is not available", async () => {
    const { user, card, input } = await openCard();
    await user.type(input, "isos");
    vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("denied"));
    await user.click(within(card).getByRole("button", { name: /twinraid\.yaml kopieren/ }));
    expect(await within(card).findByRole("alert")).toHaveTextContent("von Hand kopieren");
  });

  it("marks the levels that already name the share", async () => {
    const { user, card, input } = await openCard();
    await user.type(input, "twinraidtest");
    // twinraid.yaml und source-guard.conf; mirror.conf ist ohne check unbekannt.
    expect(within(card).getAllByTestId("new-share-present")).toHaveLength(2);
  });

  it.each([
    ["-isos", "Erlaubt sind Buchstaben"],
    ["a b", "Erlaubt sind Buchstaben"],
    ["$(reboot)", "Erlaubt sind Buchstaben"],
    ["Domains", "darf nie gespiegelt werden"],
    ["TwinRaidTest", "in anderer Schreibweise"],
  ])("gives no lines for %s", async (name, text) => {
    const { user, card, input } = await openCard();
    await user.type(input, name);
    expect(within(card).getByTestId("new-share-problem")).toHaveTextContent(text);
    expect(within(card).queryByTestId("new-share-lines")).toBeNull();
  });
});
