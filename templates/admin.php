<?php
declare(strict_types=1);
/** Admin settings host. Mounts on #territorio-admin (script added in AdminSettings::getForm), which holds aps-common's
 * startup screen until then.
 */
?>
<div id="territorio-admin"><?php print_unescaped(\APS\Common\StartupScreen::html('Territorio')); ?></div>
