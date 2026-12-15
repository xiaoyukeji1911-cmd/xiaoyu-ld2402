"""Select an already commissioned LD2402 from a local Matter Server."""

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.const import CONF_URL
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig

from .api import MatterApi, MatterApiError, RadarNode, normalize_url
from .const import (CONF_ENABLE_WRITES, CONF_ENDPOINT, CONF_ENTITY_NODE_ID, CONF_FABRIC, CONF_NODE_ID,
                    CONF_SERIAL, DEFAULT_URL, DOMAIN)


class RadarConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a radar without commissioning it again."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        matter_entries = self.hass.config_entries.async_entries("matter")
        default_url = matter_entries[0].data.get(CONF_URL, DEFAULT_URL) if matter_entries else DEFAULT_URL
        errors = {}
        if user_input is not None:
            default_url = user_input[CONF_URL]
            api = None
            try:
                self._url = normalize_url(default_url)
                api = MatterApi(async_get_clientsession(self.hass), self._url)
                nodes = await api.request("get_nodes", only_available=False)
                if not isinstance(nodes, list) or api.fabric is None:
                    raise MatterApiError("Invalid node list")
                self._fabric = api.fabric
                self._nodes = {str(node.node_id): node for item in nodes if (node := RadarNode.from_server(item))}
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            except MatterApiError:
                errors["base"] = "cannot_connect"
            finally:
                if api is not None:
                    await api.close()
            if not errors:
                if self._nodes:
                    return await self.async_step_radar()
                errors["base"] = "no_radars"
        return self.async_show_form(
            step_id="user", errors=errors,
            data_schema=vol.Schema({vol.Required(CONF_URL, default=default_url): str}),
        )

    async def async_step_radar(self, user_input=None):
        errors = {}
        if user_input is not None:
            node = self._nodes.get(user_input[CONF_NODE_ID])
            if node is not None:
                data = {CONF_URL: self._url, CONF_FABRIC: self._fabric,
                        CONF_NODE_ID: node.node_id, CONF_ENDPOINT: node.endpoint, CONF_SERIAL: node.serial}
                existing = [entry for entry in self.hass.config_entries.async_entries(DOMAIN)
                            if entry.data.get(CONF_FABRIC) == self._fabric and node.serial
                            and entry.data.get(CONF_SERIAL) == node.serial]
                online_matches = [item for item in self._nodes.values()
                                  if node.serial and item.serial == node.serial and item.available]
                if len(existing) > 1 or len(online_matches) > 1:
                    errors["base"] = "ambiguous_identity"
                elif existing:
                    entry = existing[0]
                    data[CONF_ENTITY_NODE_ID] = entry.data.get(CONF_ENTITY_NODE_ID, entry.data[CONF_NODE_ID])
                    if any(entry.data.get(key) != value for key, value in data.items()):
                        self.hass.config_entries.async_update_entry(entry, data=data)
                        return self.async_abort(reason="radar_relinked")
                    return self.async_abort(reason="already_configured")
                else:
                    await self.async_set_unique_id(f"{self._fabric}:serial:{node.serial}" if node.serial
                                                   else f"{self._fabric}:{node.node_id}")
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(title=f"Xiaoyu LD2402 ({node.serial or node.node_id})", data=data)
            else:
                errors[CONF_NODE_ID] = "invalid_node"
        options = [{"value": key, "label": f"LD2402 · {node.serial or 'Unknown serial'} · Node {key}"}
                   for key, node in sorted(self._nodes.items(), key=lambda item: int(item[0]))]
        schema = vol.Schema({vol.Required(CONF_NODE_ID): SelectSelector(SelectSelectorConfig(options=options))})
        return self.async_show_form(step_id="radar", data_schema=schema, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return RadarOptionsFlow()


class RadarOptionsFlow(OptionsFlow):
    """Enable writable entities only on a server that knows the Xiaoyu schema."""

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        schema = vol.Schema({vol.Required(CONF_ENABLE_WRITES, default=self.config_entry.options.get(
            CONF_ENABLE_WRITES, False)): bool})
        return self.async_show_form(step_id="init", data_schema=schema)
