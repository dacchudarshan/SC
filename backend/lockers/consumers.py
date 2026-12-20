from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .models import UserAccount
from .websocket import ADMIN_SENSOR_GROUP


class AdminSensorConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        user = self.scope.get("portal_user")
        if user is None:
            await self.close(code=4401)
            return
        if (
            user.role != UserAccount.Role.ADMIN
            or user.must_change_password
            or user.must_change_security_code
        ):
            await self.close(code=4403)
            return
        await self.channel_layer.group_add(ADMIN_SENSOR_GROUP, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        if self.channel_name:
            await self.channel_layer.group_discard(ADMIN_SENSOR_GROUP, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        if text_data is not None or bytes_data is not None:
            await self.close(code=4400)

    async def sensor_reading(self, event):
        await self.send_json({"type": "sensor.reading", "reading": event["reading"]})
