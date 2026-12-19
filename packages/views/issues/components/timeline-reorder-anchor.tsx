import { Component, type RefObject } from "react";
import type { VirtuosoHandle } from "react-virtuoso";
import { captureTimelineAnchor } from "../hooks/use-issue-timeline-anchor";
import { scrollToTimelineComment } from "../utils/scroll-to-timeline-comment";

interface Props {
  container: HTMLElement;
  items: readonly { id: string }[];
  virtualizer: RefObject<VirtuosoHandle | null>;
}

type Anchor = { index: number; commentId: string; offset: number };

/** Read the old DOM just before Virtuoso moves or unmounts the visible thread. */
export class TimelineReorderAnchor extends Component<Props> {
  private cancel?: () => void;

  getSnapshotBeforeUpdate(previous: Props): Anchor | null {
    const { container, items } = this.props;
    if (items === previous.items || previous.items.every((item, i) => item.id === items[i]?.id)) return null;
    const current = captureTimelineAnchor(container);
    if (!current) return null;
    const oldIndex = Number(current.el.closest<HTMLElement>("[data-item-index]")?.dataset.itemIndex);
    const root = previous.items[oldIndex];
    if (!root || items[oldIndex]?.id === root.id) return null;
    const index = items.findIndex((item) => item.id === root.id);
    return index < 0 ? null : { index, ...current.anchor };
  }

  componentDidUpdate(_previous: Props, _state: unknown, anchor: Anchor | null) {
    if (!anchor) return;
    this.cancel?.();
    this.cancel = scrollToTimelineComment({
      container: this.props.container, virtualizer: this.props.virtualizer.current, ...anchor,
    });
  }

  componentWillUnmount() { this.cancel?.(); }
  render() { return null; }
}
