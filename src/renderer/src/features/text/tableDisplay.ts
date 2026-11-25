import type { TableAnalysisItem } from '@/lib/api.text'

/**
 * 表格统一以 PDF 原图作为默认主视图。
 *
 * 表格是版面信息最密集的内容：合并单元格、单元格内换行、横向表头和
 * 多层表头都可能在结构化重建时丢失。结构化结果仍然保留，用户可以主动
 * 切换到它进行复制、检索和后续整理，但不能让重建结果覆盖原始版面。
 */
export function tablePrefersImage(_t: TableAnalysisItem): boolean {
  return true
}

export function tableDisplayReason(t: TableAnalysisItem): string {
  if (t.kind === 'figure_data') return '图像中的数据表，原图更可靠'
  if (t.source === 'vision') return '视觉识别结果，原图优先'
  if (t.source === 'layout' && t.data?.layout && t.data.layout.confidence < 0.9) return '默认显示表格原图；文字层坐标核对可信度较低'
  if ((t.data?.unverified_cells?.length ?? 0) > 0 || (t.data?.misplaced_cells?.length ?? 0) > 0) return '默认显示表格原图；部分单元格未能核对'
  if ((t.data?.unreadable ?? 0) > 0) return '默认显示表格原图；有单元格无法确认'
  return '默认显示表格原图，结构化结果可用于复制或检索'
}
