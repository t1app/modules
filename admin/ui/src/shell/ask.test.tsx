import { act, render, renderHook, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { Ask } from './Ask.tsx'
import { useAsk } from './useAsk.ts'

const QUESTION = { title: 'Sure?', yes: 'Yes' }

test('a question replaced by another one is answered with no', async () => {
  const { result } = renderHook(useAsk)
  const answers: string[] = []
  await act(async () => {
    void result.current.ask(QUESTION).then((yes) => answers.push(`first ${yes}`))
    void result.current.ask(QUESTION).then((yes) => answers.push(`second ${yes}`))
  })
  expect(answers).toEqual(['first false'])
  await act(async () => result.current.answer(true))
  expect(answers).toEqual(['first false', 'second true'])
})

test('a dialog the browser closed is answered with no', () => {
  const onAnswer = vi.fn<(yes: boolean) => void>()
  render(<Ask question={QUESTION} onAnswer={onAnswer} />)
  const dialog = screen.getByRole('dialog') as HTMLDialogElement
  dialog.dispatchEvent(new Event('close')) // of the question before: this one is open
  expect(onAnswer).not.toHaveBeenCalled()
  dialog.close()
  dialog.dispatchEvent(new Event('close'))
  expect(onAnswer).toHaveBeenCalledExactlyOnceWith(false)
})
