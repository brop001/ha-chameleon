# Chameleon Smart Home for Home Assistant

This local integration uses your controller's state registers, heating zones and API Actor webhook. Version 3.4.0 uses the same integration domain, entity identities and device identifiers as the manual 3.3 installation. The gate remains a switch. Wall buttons are binary sensors.

## Migrate your existing installation

1. Create a full Home Assistant backup and download it. In Settings → Devices & services → Chameleon Smart Home, note the device/entity counts and a few entity IDs you use in automations.
2. **Before downloading the integration in HACS**, open the Home Assistant Terminal add-on. Copy the running installation's device map into the configuration root. This command preserves any existing destination and checks that the two files are identical. Proceed only when the confirmation appears.

   ```sh
   cd /config && cp -n custom_components/chameleon/devices.py chameleon_devices.py && cmp custom_components/chameleon/devices.py chameleon_devices.py && echo "Device map verified"
   ```

   With File Editor instead, copy the full contents of the old devices.py into a file named chameleon_devices.py beside configuration.yaml. Preserve names, capitalization and register numbers exactly. An existing destination with different contents needs review before continuing.

3. In HACS open the menu → Custom repositories. Add https://github.com/brop001/ha-chameleon with type **Integration**. Find Chameleon Smart Home in HACS and download it. Keep your existing Chameleon entry under Settings → Devices & services throughout the upgrade.
4. Restart Home Assistant. Open the existing entry and compare the devices, entities and IDs you recorded. Test a light from HA, then operate a physical wall button or sensor to verify incoming events. Existing API Actor webhook settings carry over.
5. For future changes edit /config/chameleon_devices.py. Restart HA after editing. HACS manages the integration folder separately.

## Troubleshooting and rollback

If setup reports a device-map error, check the path and copy the original file from backup. The loader reads literal lists and dictionaries for all ten original groups. Empty lists are supported. It never executes the file. If entities appear missing or duplicated, check the map and original config entry before changing automations. To roll back, restore the pre-upgrade backup and restart Home Assistant. The controller's programming is independent of this update.
