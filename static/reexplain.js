import { icon } from "./ui.js";

export function retryActions(id = 0, previous = 0) {
  const action = id ? `data-do="reexplain" data-id="${Number(id)}"` : 'data-do="explainChoice"';
  return `<div class="retry-actions">
    <button type="button" ${action} title="换个角度解释原内容">${icon("refresh")}重新解释</button>
    <button type="button" ${action} data-feedback="1" aria-haspopup="dialog" title="告诉模型哪里没讲清楚">${icon("edit")}补充反馈</button>
    ${previous ? `<button type="button" data-do="locate" data-id="${Number(previous)}">上一版 #${Number(previous)}</button>` : ""}
  </div>`;
}

// 独立于选择题和聊天输入框，取消时不改变原来的选择或草稿。
export async function retryFeedback(button) {
  if (!button.dataset.feedback) return "";
  const box = document.createElement("dialog");
  box.className = "retry-dialog";
  box.setAttribute("aria-labelledby", "retry-title");
  box.innerHTML = `<form method="dialog">
    <label id="retry-title" for="retry-note">哪里没讲清楚？<small>选填，仅用于这次解释</small></label>
    <textarea class="field" id="retry-note" rows="4" maxlength="4000" autofocus placeholder="比如，第二步跳得太快，能用具体数字演示吗？"></textarea>
    <div class="actions"><button value="cancel">取消</button><button class="primary" value="send">重新解释</button></div>
  </form>`;
  document.body.append(box);
  box.onkeydown = (event) => event.stopPropagation();
  return new Promise((resolve) => {
    box.onclose = () => {
      const note = box.querySelector("textarea").value.trim();
      box.remove();
      resolve(box.returnValue === "send" ? note : null);
    };
    box.showModal();
  });
}
