/** analysis API 函数层入口（按业务域拆分，聚合导出）。

对外 import 路径不变：from "@/api/client" / from "./client" 均解析到本文件。
 */

export * from "./novels"
export * from "./settings"
export * from "./chapters"
export * from "./entities"
export * from "./world"
export * from "./views"
export * from "./analysis"
export * from "./chat"
export * from "./encyclopedia"
export * from "./outline"
export { apiFetch } from "./_base"
