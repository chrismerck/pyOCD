# pyOCD debugger
# Copyright (c) 2025 Chris Merck
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
STM32WB family support for pyOCD.

This module provides family-specific handling for STM32WB series microcontrollers,
addressing the OPTVERR (Option Validity Error) flag issue that affects flash
operations on these devices.

The OPTVERR flag in the FLASH_SR register gets set during certain operations
and can cause flash reads to fail or return incorrect data. This implementation
clears the flag before flash operations to ensure reliable programming.
"""

import logging
from typing import cast

from ...coresight.coresight_target import CoreSightTarget
from ...core.memory_map import FlashRegion, MemoryType
from ...flash.flash import Flash

LOG = logging.getLogger(__name__)

# STM32WB Flash Controller Registers
# Base address for flash controller on STM32WB series
FLASH_BASE = 0x58004000

# Flash Status Register
FLASH_SR = FLASH_BASE + 0x10

# FLASH_SR bit definitions
FLASH_SR_BSY = (1 << 16)      # Busy flag
FLASH_SR_OPTVERR = (1 << 15)  # Option validity error
FLASH_SR_RDERR = (1 << 14)    # PCROP read error
FLASH_SR_FASTERR = (1 << 9)   # Fast programming error
FLASH_SR_MISERR = (1 << 8)    # Fast programming data miss error
FLASH_SR_PGSERR = (1 << 7)    # Programming sequence error
FLASH_SR_SIZERR = (1 << 6)    # Size error
FLASH_SR_PGAERR = (1 << 5)    # Programming alignment error
FLASH_SR_WRPERR = (1 << 4)    # Write protection error
FLASH_SR_PROGERR = (1 << 3)   # Programming error
FLASH_SR_OPERR = (1 << 1)     # Operation error
FLASH_SR_EOP = (1 << 0)       # End of operation

# All clearable error flags (write-1-to-clear)
FLASH_SR_CLEAR_ERRORS = (
    FLASH_SR_OPTVERR |
    FLASH_SR_RDERR |
    FLASH_SR_FASTERR |
    FLASH_SR_MISERR |
    FLASH_SR_PGSERR |
    FLASH_SR_SIZERR |
    FLASH_SR_PGAERR |
    FLASH_SR_WRPERR |
    FLASH_SR_PROGERR |
    FLASH_SR_OPERR |
    FLASH_SR_EOP
)


class STM32WBFlash(Flash):
    """
    Flash programming class for STM32WB series microcontrollers.

    This class extends the base Flash class to handle STM32WB-specific issues,
    particularly the OPTVERR flag that must be cleared before flash operations.

    The OPTVERR (Option Validity Error) flag is known to be set on virgin/new
    STM32WB devices and after certain operations. When set, it can cause flash
    reads to fail or return incorrect data, leading to verification failures
    even when programming succeeded.
    """

    def prepare_target(self):
        """
        Prepare the target for flash operations.

        This method clears the OPTVERR flag and other error flags in the FLASH_SR
        register before flash algorithm execution. This is necessary because:

        1. OPTVERR is set on virgin STM32WB samples at power-up
        2. OPTVERR can be set during normal flash operations
        3. When OPTVERR is set, flash reads may fail or return incorrect data

        The flags are cleared by writing 1 to the respective bits (write-1-to-clear).
        """
        # Read current status register value
        sr = self.target.read32(FLASH_SR)

        # Check if any error flags are set
        if sr & FLASH_SR_CLEAR_ERRORS:
            LOG.debug("STM32WB FLASH_SR=0x%08x, clearing error flags", sr)

            # Check specifically for OPTVERR which is the most problematic
            if sr & FLASH_SR_OPTVERR:
                LOG.info("STM32WB: Clearing OPTVERR flag (Option Validity Error)")

            # Clear all error flags by writing 1 to each bit (write-1-to-clear behavior)
            self.target.write32(FLASH_SR, sr & FLASH_SR_CLEAR_ERRORS)

            # Verify the flags were cleared
            sr_after = self.target.read32(FLASH_SR)
            if sr_after & FLASH_SR_CLEAR_ERRORS:
                LOG.warning("STM32WB: Some FLASH_SR error flags not cleared: 0x%08x",
                           sr_after & FLASH_SR_CLEAR_ERRORS)
        else:
            LOG.debug("STM32WB FLASH_SR=0x%08x, no error flags set", sr)

    def restore_target(self):
        """
        Restore the target after flash operations.

        Clear any error flags that may have been set during flash operations
        to leave the device in a clean state.
        """
        # Clear any error flags that may have been set during flash operations
        sr = self.target.read32(FLASH_SR)
        if sr & FLASH_SR_CLEAR_ERRORS:
            LOG.debug("STM32WB: Clearing error flags after flash operation: 0x%08x",
                     sr & FLASH_SR_CLEAR_ERRORS)
            self.target.write32(FLASH_SR, sr & FLASH_SR_CLEAR_ERRORS)


class STM32WB(CoreSightTarget):
    """
    Family class for STM32WB series microcontrollers.

    This class provides STM32WB-specific handling for pyOCD, particularly for
    flash programming issues related to the OPTVERR flag.

    Supported devices include:
    - STM32WB55xx
    - STM32WB35xx
    - STM32WB15xx
    - STM32WB10xx
    - STM32WB5Mxx
    - STM32WBA series (STM32WBA52, STM32WBA54, STM32WBA55)
    """

    VENDOR = "STMicroelectronics"

    def create_init_sequence(self):
        """
        Create the initialization sequence with STM32WB-specific hooks.

        This method inserts a task before create_flash to set the flash_class
        on all flash regions to use STM32WBFlash, which handles the OPTVERR issue.
        """
        seq = super().create_init_sequence()

        # Insert our flash class setup before create_flash runs
        seq.insert_before('create_flash', ('setup_stm32wb_flash', self._setup_flash_class))

        return seq

    def _setup_flash_class(self):
        """
        Set up the STM32WB-specific flash class for all flash regions.

        This method iterates through all flash regions in the memory map and
        sets their flash_class to STM32WBFlash, which handles OPTVERR clearing.
        """
        LOG.debug("STM32WB: Setting up custom flash class for OPTVERR handling")

        for region in self.memory_map.iter_matching_regions(type=MemoryType.FLASH):
            region = cast(FlashRegion, region)
            LOG.debug("STM32WB: Setting flash_class for region '%s' at 0x%08x",
                     region.name, region.start)
            region.flash_class = STM32WBFlash

    def clear_flash_errors(self):
        """
        Utility method to clear all flash error flags.

        This can be called manually if needed to clear errors outside of
        flash programming operations.
        """
        sr = self.read32(FLASH_SR)
        if sr & FLASH_SR_CLEAR_ERRORS:
            LOG.info("STM32WB: Clearing FLASH_SR error flags: 0x%08x", sr)
            self.write32(FLASH_SR, sr & FLASH_SR_CLEAR_ERRORS)
            return True
        return False
