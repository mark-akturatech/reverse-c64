// PHA / PHA / PHP / RTI as a jump: the RTI goes to the pushed word exactly (no +1).
BasicUpstart2(start)
start:  lda #>target
        pha
        lda #<target
        pha
        php
        rti
        .byte 2,2,2
target: inc $d020
        jmp target
