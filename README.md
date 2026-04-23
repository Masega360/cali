# Cali

AI calendar assistant via WhatsApp. Write naturally, Cali handles the rest.

## Structure

```
core/
  domain/      # Event, Notification entities
  ports/       # Interfaces: MessageReceiver, AIParser, EventStore, Scheduler, Notifier
  usecases/    # Business logic: CreateEvent, TriggerNotification

adapters/
  meta/        # WhatsApp Cloud API (Notifier + MessageReceiver)
  bedrock/     # Amazon Bedrock Claude (AIParser)
  dynamodb/    # DynamoDB (EventStore)
  eventbridge/ # EventBridge Scheduler (Scheduler)

infra/
  lambda/      # AWS Lambda handlers
  server/      # Alternative: local server
```

## Stack
- Python
- AWS: Lambda, DynamoDB, EventBridge Scheduler, Bedrock (Claude)
- Meta WhatsApp Cloud API
