/** 投递管理模式：显式 real/mock，默认继承助手模式；真实接口失败不回退 Mock。 */
import { IS_MOCK_ASSISTANT } from "./assistantMode";

const configured = import.meta.env.VITE_APPLICATIONS_MODE;
if (configured !== undefined && configured !== "real" && configured !== "mock") {
  throw new Error("VITE_APPLICATIONS_MODE 只能是 real 或 mock");
}

export const IS_MOCK_APPLICATIONS =
  configured === "mock" || (configured === undefined && IS_MOCK_ASSISTANT);
export const APPLICATIONS_MODE_LABEL = IS_MOCK_APPLICATIONS ? "合成演示模式" : "真实业务模式";
