// Undocumented opcodes (LAX, SAX, DCP) as proven code (control-flow-edges regression).
BasicUpstart2(start)
start:  lax $fb
        sax $fc
        dcp $fd
        bne start
        inc $d020
        jmp start
