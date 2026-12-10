"use client";

import { MessageStudio } from "@/components/messages/message-studio";

/** Everything Sendox wrote for this brand: asked for at the top, listed below
 *  with how each one checked out and how it did once sent.
 *
 *  The screen draws its own header, because the channel tabs and "New
 *  message" beside the title act on the list underneath them.
 */
export default function MessagesPage() {
  return <MessageStudio />;
}
