# SSH 身份

先核对已登记的 known_hosts，再用 ssh-check。BatchMode、StrictHostKeyChecking 强制启用，复用的控制套接字禁用。expect 要求 hostname 和 user，可加 port、proxyjump、hostkeyalias。jump 描述跳板的同类固定项，source 校验目标看到的来源，identity 校验短主机名，machine_id_file 指向本机预先持有的机器编号。不得信任现场新读到的身份作为唯一依据。

普通连接可指定同一用户、同一机器的 fallback 别名。只在连接预检明确不可达时选路。认证失败、密钥变动、已执行的传输或命令失败都不重放。受限跳板单独建用途并人工选择。
