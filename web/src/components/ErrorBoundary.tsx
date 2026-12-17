import { Component, type ReactNode } from 'react'

interface Props {
  onReset: () => void
  children: ReactNode
  resetKey: string
}

interface State {
  error: Error | null
  key: string
}

/** Keeps a rendering failure in one panel recoverable instead of blanking the page. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null, key: this.props.resetKey }

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error }
  }

  static getDerivedStateFromProps(props: Props, state: State): Partial<State> | null {
    // A different dataset or tab clears the error.
    return props.resetKey !== state.key ? { error: null, key: props.resetKey } : null
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <div className="notice notice-error" role="alert">
        <h3>This view could not be displayed</h3>
        <p>{this.state.error.message.slice(0, 300)}</p>
        <button type="button" onClick={this.props.onReset}>
          Back to the Orders demo
        </button>
      </div>
    )
  }
}
