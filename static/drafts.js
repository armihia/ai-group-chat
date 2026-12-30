// 草稿只属于当前窗口和当前讨论。已经发送的正文不再从草稿中恢复。
const privateValue =
  /(?:\b(?:sk-|ghp_|github_pat_|glpat-|xox[baprs]-|AKIA|AIza|Bearer\s|authorization\s*:|cookie\s*:)|(?:token\b|password\b|api.?key|密码|密钥|口令|私钥|凭证|令牌)\s*(?:[是为:：=]|\s+\S{6,})|-----BEGIN|https?:\/\/[^\s/@]+:[^\s/@]+@)/i;

export const safeText = (value) => (typeof value === "string" && !privateValue.test(value) ? value : "");
const valueKey = (rid) => "draft:" + rid;
const detailKey = (rid) => "draft-target:" + rid;

export function discardDraft(rid, text) {
  try {
    if (text !== undefined && sessionStorage.getItem(valueKey(rid)) !== text) return;
    sessionStorage.removeItem(valueKey(rid));
    sessionStorage.removeItem(detailKey(rid));
  } catch {}
}

export function keepDraft(rid, text, reply, quote, target, models) {
  if (!rid) return;
  if (text && !safeText(text)) return discardDraft(rid, undefined);
  const meta = {
    to: reply?.id,
    selection: safeText(reply?.selection),
    quote: safeText(quote),
    target,
    models,
  };
  if ((reply?.selection && !meta.selection) || (quote && !meta.quote)) return discardDraft(rid, undefined);
  try {
    if (!text && !reply && !quote && !target && !Object.keys(models).length)
      return discardDraft(rid, undefined);
    sessionStorage.setItem(valueKey(rid), text);
    sessionStorage.setItem(detailKey(rid), JSON.stringify(meta));
  } catch {
    discardDraft(rid, undefined);
  }
}

export function savedDraft(data) {
  const rid = data.room.id;
  let text = "",
    meta;
  try {
    text = sessionStorage.getItem(valueKey(rid)) || "";
    meta = JSON.parse(sessionStorage.getItem(detailKey(rid)) || "{}");
  } catch {}
  const m = data.messages.find((r) => r.id === meta?.to);
  const reply = m ? { ...m, selection: meta.selection || undefined } : null;
  return {
    text,
    reply,
    quote: reply ? null : meta?.quote || null,
    target: meta?.target === "save" || (!!meta?.to && !m) ? "save" : "",
    models: meta?.models || {},
    missing: !!meta?.to && !m,
  };
}
