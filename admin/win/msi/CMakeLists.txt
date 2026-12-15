# SPDX-FileCopyrightText: 2020 Nextcloud GmbH and Nextcloud contributors
# SPDX-License-Identifier: GPL-2.0-or-later
if(CMAKE_SIZEOF_VOID_P MATCHES 4)
    set(MSI_BUILD_ARCH x86)
else()
    set(MSI_BUILD_ARCH x64)
endif()

string(SUBSTRING ${GIT_SHA1} 0 7 GIT_REVISION)

set(VERSION "${MIRALL_VERSION_MAJOR}.${MIRALL_VERSION_MINOR}.${MIRALL_VERSION_PATCH}.${MIRALL_VERSION_BUILD}")

<<<<<<< HEAD
if (NOT MIRALL_VERSION_SUFFIX OR MIRALL_VERSION_SUFFIX MATCHES "git")
=======
if (NOT DEFINED MIRALL_VERSION_SUFFIX OR MIRALL_VERSION_SUFFIX STREQUAL "" OR MIRALL_VERSION_SUFFIX MATCHES "git")
>>>>>>> cb77c63ff8fe9a895b7cd926a2947bd3e4ee64c4
    set(VERSION_SUFFIX "")
else()
    set(VERSION_SUFFIX "-${MIRALL_VERSION_SUFFIX}")
endif()

# XEN-373: the MSI ProductVersion stays on the client version (35.x), because a
# CalVer ProductVersion such as 26.11.11.2 would be lower than the 35.0.50.0
# already installed. Apps shows ProductVersion, so a release build names its
# release in the product name ("Xenia Files 26.11.11.2") and in the ARP comments.
if (XENIA_RELEASE_VERSION)
    set(MSI_PRODUCT_NAME "${APPLICATION_NAME} ${XENIA_RELEASE_VERSION}")
    set(MSI_VERSION_DESC "${XENIA_RELEASE_VERSION} (client ${MIRALL_VERSION}, Git revision ${GIT_REVISION})")
else()
    # XEN-512: not MIRALL_HUMAN_VERSION_STRING, which is upstream's preversion
    # ("35.1.0 alpha") whenever PATCH >= 50. Apps & features shows this comment,
    # so it names the same client version as ProductVersion.
    set(MSI_PRODUCT_NAME "${APPLICATION_NAME}")
    set(MSI_VERSION_DESC "${MIRALL_VERSION} (Git revision ${GIT_REVISION})")
endif()

set(MSI_INSTALLER_FILENAME "${APPLICATION_SHORTNAME}-${VERSION}${VERSION_SUFFIX}-${MSI_BUILD_ARCH}.msi")

# WiX identifiers may only hold letters, digits, '_' and '.', and a branded name
# such as "Xenia Files" (or the executable name "xenia-files") does not qualify.
# Two values in the MSI are such identifiers: the app icon's Id, and the embedded
# cabinet's stream name (light.exe fails ICE03 on "xenia-files.cab"). Both use
# this sanitised name.
string(REGEX REPLACE "[^A-Za-z0-9_.]" "" MSI_ID_NAME "${APPLICATION_SHORTNAME}")

# The client build generates the .ico (src/gui, ecm_add_app_icon) but never installs
# it, and Nextcloud.wxs expects it next to the executable in the harvested dir.
install(FILES "${CMAKE_BINARY_DIR}/src/gui/${APPLICATION_ICON_NAME}.ico"
    DESTINATION bin
    RENAME "${MSI_ID_NAME}.ico")

configure_file(RegistryCleanup.vbs.in ${CMAKE_CURRENT_BINARY_DIR}/RegistryCleanup.vbs)
configure_file(OEM.wxi.in ${CMAKE_CURRENT_BINARY_DIR}/OEM.wxi)
configure_file(collect-transform.xsl.in ${CMAKE_CURRENT_BINARY_DIR}/collect-transform.xsl)
configure_file(make-msi.bat.in ${CMAKE_CURRENT_BINARY_DIR}/make-msi.bat)

install(FILES
        ${CMAKE_CURRENT_BINARY_DIR}/OEM.wxi
        ${CMAKE_CURRENT_BINARY_DIR}/collect-transform.xsl
        ${CMAKE_CURRENT_BINARY_DIR}/make-msi.bat
        EnsureACL.js
        Platform.wxi
        Nextcloud.wxs
        ${CMAKE_CURRENT_BINARY_DIR}/RegistryCleanup.vbs
        RegistryCleanupCustomAction.wxs
        InstallScopeDlg.wxs
        InstallScopeDlg_en-us.wxl
        InstallScopeDlg_de-de.wxl
        InstallScopeDlg_fr-fr.wxl
        InstallScopeDlg_it-it.wxl
        InstallScopeDlg_es-es.wxl
        gui/banner.bmp
        gui/dialog.bmp
    DESTINATION msi/)
