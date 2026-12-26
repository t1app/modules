import type { ComponentType } from 'react'
import type { Kind } from '../wire.ts'
import { BoolWidget } from './BoolWidget.tsx'
import { ChoiceWidget } from './ChoiceWidget.tsx'
import { DateTimeWidget } from './DateTimeWidget.tsx'
import { DateWidget } from './DateWidget.tsx'
import { LongWidget } from './LongWidget.tsx'
import { MoneyWidget } from './MoneyWidget.tsx'
import { NumberWidget } from './NumberWidget.tsx'
import type { WidgetProps } from './props.ts'
import { RelatedManyWidget } from './RelatedManyWidget.tsx'
import { RelatedWidget } from './RelatedWidget.tsx'
import { TagsWidget } from './TagsWidget.tsx'
import { TextWidget } from './TextWidget.tsx'

/** The widgets of one value. Photos and rows have theirs in FieldBox.tsx, and a link is only
 * read (Value.tsx). */
const WIDGETS: Partial<Record<Kind, ComponentType<WidgetProps>>> = {
  text: TextWidget,
  long: LongWidget,
  number: NumberWidget,
  money: MoneyWidget,
  choice: ChoiceWidget,
  bool: BoolWidget,
  date: DateWidget,
  datetime: DateTimeWidget,
  tags: TagsWidget,
  related: RelatedWidget,
}

export function Widget(props: WidgetProps) {
  const { kind, many } = props.field
  const One = kind === 'related' && many ? RelatedManyWidget : (WIDGETS[kind] ?? TextWidget)
  return <One {...props} />
}
